"""How far to trust the shortlist: my labels (data/labels.csv) against the scoring model's newest score per job.
Metrics are pure functions over `Labelled` rows; the CLI does the reading and printing. See ADR-017."""
from __future__ import annotations

import csv
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from jobhunt.storage.models import Job, Score

LABELS_FILE = "labels.csv"
COLUMNS = ("job_id", "my_relevant", "my_score")
TOP_K = 10
TARGET_PRECISION = 0.70
MIN_LABELS = 30          # below this the metrics are too noisy to act on
DECISIONS = ("APPLY", "WATCH", "SKIP")


class LabelError(ValueError):
    """labels.csv is malformed; the message names the file and line."""


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    job_id: str = Field(min_length=1)
    my_relevant: int = Field(ge=0, le=1)   # would I apply? 1 / 0
    my_score: int = Field(ge=0, le=100)


def read_labels(path: Path) -> dict[str, Label]:
    """Labels by job id, in first-seen order. A job labelled twice keeps its last row (relabelling appends).
    A missing file is no labels; a bad header or row raises LabelError naming the line."""
    path = Path(path)
    if not path.is_file():
        return {}
    labels: dict[str, Label] = {}
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = [h.strip() for h in next(reader, [])]
        if tuple(header) != COLUMNS:
            raise LabelError(f"{path}: header must be {','.join(COLUMNS)}, got {','.join(header) or '(empty)'}")
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            try:
                label = Label.model_validate(dict(zip(COLUMNS, (c.strip() for c in row), strict=True)))
            except (ValueError, ValidationError) as exc:
                raise LabelError(f"{path} line {reader.line_num}: {row}: {_first_error(exc)}") from None
            labels[label.job_id] = label
    return labels


def _first_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        e = exc.errors()[0]
        return f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
    return f"expected {len(COLUMNS)} columns ({','.join(COLUMNS)})"


def append_label(path: Path, label: Label) -> None:
    """Append one row (header first if the file is new), so a quit mid-session keeps every saved label."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.is_file() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        if new:
            w.writerow(COLUMNS)
        w.writerow([label.job_id, label.my_relevant, label.my_score])


@dataclass(frozen=True)
class Labelled:
    """One labelled job joined with its newest LLM score."""
    job_id: str
    title: str
    company: str
    llm_score: int
    decision: str
    reasons: list[str]
    my_relevant: int
    my_score: int


@dataclass
class EvalReport:
    items: list[Labelled]
    unscored: list[str] = field(default_factory=list)   # labelled ids with no LLM score in the DB


def evaluate(labels: dict[str, Label], scored: Iterable[tuple[Job, Score]]) -> EvalReport:
    """Join labels to `ScoreRepo.scored()` rows (each job's newest LLM score)."""
    by_id = {job.id: (job, s) for job, s in scored}
    items = [Labelled(job_id=job.id, title=job.title, company=job.company, llm_score=s.llm_score,
                      decision=s.decision or "-", reasons=list(s.reasons), my_relevant=lab.my_relevant,
                      my_score=lab.my_score)
             for lab in labels.values() if lab.job_id in by_id for job, s in [by_id[lab.job_id]]]
    return EvalReport(items=sorted(items, key=lambda i: i.job_id),
                      unscored=sorted(j for j in labels if j not in by_id))


def precision_at_k(items: Sequence[Labelled], k: int = TOP_K) -> tuple[float | None, int]:
    """Share of the top-k by llm_score (ties by job id) I marked relevant, and the k actually used."""
    top = sorted(items, key=lambda i: (-i.llm_score, i.job_id))[:k]
    return (sum(i.my_relevant for i in top) / len(top) if top else None), len(top)


def _ranks(values: Sequence[float]) -> list[float]:
    """1-based ranks; tied values share their average rank."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    start = 0
    while start < len(order):
        end = start
        while end + 1 < len(order) and values[order[end + 1]] == values[order[start]]:
            end += 1
        for j in range(start, end + 1):
            ranks[order[j]] = (start + end) / 2 + 1
        start = end + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Spearman's rho (Pearson on average ranks). None when undefined: under 2 points or no spread."""
    if len(xs) != len(ys):
        raise ValueError("spearman needs equal-length inputs")
    if len(xs) < 2:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    vx, vy = sum((a - mx) ** 2 for a in rx), sum((b - my) ** 2 for b in ry)
    return cov / math.sqrt(vx * vy) if vx and vy else None


def decision_agreement(items: Sequence[Labelled]) -> tuple[float | None, dict[tuple[str, int], int]]:
    """Share of jobs where the model's APPLY matches my "relevant" (WATCH and SKIP count as not relevant), plus
    the decision × my_relevant counts so WATCH's split stays visible."""
    table = {(d, r): 0 for d in DECISIONS for r in (1, 0)}
    for i in items:
        table[(i.decision, i.my_relevant)] = table.get((i.decision, i.my_relevant), 0) + 1
    agree = sum((i.decision == "APPLY") == bool(i.my_relevant) for i in items)
    return (agree / len(items) if items else None), table


def disagreements(items: Sequence[Labelled], n: int = 5) -> list[Labelled]:
    """The n largest |llm_score - my_score| gaps, ties by job id."""
    return sorted(items, key=lambda i: (-abs(i.llm_score - i.my_score), i.job_id))[:n]


def _f(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def format_report(report: EvalReport) -> list[str]:
    items = report.items
    lines = [f"{len(items)} labelled job(s) with an LLM score"]
    if len(items) < MIN_LABELS:
        lines.append(f"  (fewer than {MIN_LABELS}: treat these numbers as rough; `jobhunt label` adds more)")
    if report.unscored:
        lines.append(f"  {len(report.unscored)} label(s) have no LLM score in this database: "
                     f"{', '.join(j[:10] for j in report.unscored[:5])}" + (" ..." if len(report.unscored) > 5 else ""))
    p, k = precision_at_k(items)
    verdict = "" if p is None else ("  ok" if p >= TARGET_PRECISION else "  below target: review before trusting")
    lines.append(f"{'precision@' + str(TOP_K):<18} {_f(p)}  (top {k} by llm_score; target >= {TARGET_PRECISION:.2f})"
                 + verdict)
    lines.append(f"{'Spearman':<18} {_f(spearman([i.llm_score for i in items], [i.my_score for i in items]))}"
                 "  (llm_score vs my_score)")
    rate, table = decision_agreement(items)
    lines.append(f"{'decision agreement':<18} {_f(rate)}  (APPLY = relevant; WATCH/SKIP = not)")
    for d in [*DECISIONS, *sorted({d for d, _ in table} - set(DECISIONS))]:
        lines.append(f"    {d:<6} relevant {table.get((d, 1), 0):>3}   not relevant {table.get((d, 0), 0):>3}")
    worst = disagreements(items)
    if worst:
        lines.append("Biggest disagreements (llm_score vs mine):")
    for i in worst:
        lines.append(f"  {i.job_id[:10]}  llm {i.llm_score:>3} {i.decision:<5} | mine {i.my_score:>3} "
                     f"{'relevant' if i.my_relevant else 'not relevant'} | {i.company[:24]}: {i.title[:50]}")
        lines += [f"      - {r}" for r in i.reasons]
    return lines
