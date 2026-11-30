"""`jobhunt label`: walk scored jobs I haven't labelled, best LLM score first, and append my verdict to labels.csv.
Blind on purpose: the card never shows the model's score, decision or reasons, so they can't anchor my label.
Terminal I/O is injected (`ask`, `say`), so the walk is testable without a terminal."""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path

from jobhunt.storage.models import Job, Score

from .evaluate import Label, append_label

EXCERPT_CHARS = 700
QUIT = object()


def unlabeled(scored: Iterable[tuple[Job, Score]], labelled: Iterable[str]) -> list[tuple[Job, Score]]:
    """`ScoreRepo.scored()` rows (best first) whose job has no label yet."""
    done = set(labelled)
    return [(job, s) for job, s in scored if job.id not in done]


def card(job: Job, n: int, total: int) -> list[str]:
    where = "remote" if job.is_remote else (job.location or "-")
    text = re.sub(r"\s+", " ", job.description or "").strip()
    excerpt = text[:EXCERPT_CHARS] + (" ..." if len(text) > EXCERPT_CHARS else "")
    return ["", f"[{n}/{total}] {job.title}", f"    {job.company} | {where} | {job.id[:10]}", f"    {job.url}",
            f"    {excerpt or '(no description)'}"]


def _ask_until(ask: Callable[[str], str], prompt: str, parse: Callable[[str], object]) -> object:
    while True:
        value = parse(ask(prompt).strip().lower())
        if value is not None:
            return value


def _relevant(answer: str) -> object:
    return {"y": 1, "yes": 1, "n": 0, "no": 0, "s": "skip", "skip": "skip", "q": QUIT, "quit": QUIT}.get(answer)


def _score(answer: str) -> object:
    if answer in ("q", "quit"):
        return QUIT
    return int(answer) if answer.isdigit() and 0 <= int(answer) <= 100 else None


def label_jobs(queue: list[tuple[Job, Score]], path: Path, *, ask: Callable[[str], str],
               say: Callable[[str], None], limit: int | None = None) -> int:
    """Ask about each job in turn; each answer is appended at once. Returns how many labels were saved.
    `q` (or end of input, which the CLI maps to `q`) stops; `s` skips a job without labelling it."""
    saved = 0
    for n, (job, _) in enumerate(queue, 1):
        if limit is not None and saved >= limit:
            break
        for line in card(job, n, len(queue)):
            say(line)
        relevant = _ask_until(ask, "Would you apply? [y]es / [n]o / [s]kip / [q]uit", _relevant)
        if relevant is QUIT:
            break
        if relevant == "skip":
            continue
        score = _ask_until(ask, "Your fit score 0-100 (q to quit)", _score)
        if score is QUIT:
            break
        append_label(path, Label(job_id=job.id, my_relevant=relevant, my_score=score))
        saved += 1
    return saved
