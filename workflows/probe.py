"""One local S³ development exercise. The runtime never sees a grader or reference."""

from sss.curriculum import exercise_for
from sss.evaluation import implementation_identity
from sss.foundations import check
from sss.records import digest

from .runtime import Run


def probe(run: Run, skill: str, index: int, seed: int, max_tokens: int):
    exercise = exercise_for(skill, "development", index, seed=seed)
    public = exercise.public()
    run.prepare("Follow the requested answer format exactly. This is a direct-answer assessment.")
    answer = run.fork("case-" + public["id"][:32], public["prompt"], max_tokens=max_tokens)
    verdict = "unavailable"
    if answer["status"] == "complete":
        verdict = "pass" if check(exercise, answer["text"]) else "fail"
    record = {
        "purpose": "development",
        "skill": skill,
        "index": index,
        "seed": seed,
        "sss_implementation": implementation_identity(),
        "case_id": public["id"],
        "profile": run.profile,
        "status": verdict,
        "answer_sha256": digest(answer.get("text")),
        "inference": {k: v for k, v in answer.items() if k != "text"},
    }
    return {**record, "evidence_sha256": digest(record)}
