"""Manual entry point: tailor the bank to one posting's keyword file.

    python -m jobhunt.resume.cli reference/jds/dl_remote_mle.json out/dl [max_pages]
    jobhunt-tailor reference/jds/hybrid_causal_dl.json out/hybrid 1        # (after `pip install -e .`)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from jobhunt.core.contracts import TailorRequest

from .bank import load_bank
from .engine import tailor
from .matching import Vocabulary
from .settings import load_settings


def find_root(start: Path) -> Path:
    for p in [start, *start.parents, *Path(__file__).resolve().parents]:
        if (p / "config" / "resume_bank.yaml").exists():
            return p
    raise SystemExit("could not find config/resume_bank.yaml; run from the repo root or pass --root")


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(prog="jobhunt-tailor", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jd", type=Path, help="JSON with job_title, archetype_mix, jd_keywords")
    ap.add_argument("out", type=Path, help="output folder")
    ap.add_argument("max_pages", nargs="?", type=int, help="override layout.max_pages (e.g. 1 for a stress test)")
    ap.add_argument("--root", type=Path, help="repo root (default: auto-detect)")
    args = ap.parse_args(argv)

    root = args.root or find_root(Path.cwd())
    result = tailor(
        bank=load_bank(root / "config/resume_bank.yaml"),
        vocab=Vocabulary.load(root / "config/aliases.yaml"),
        request=TailorRequest.model_validate_json(args.jd.read_text(encoding="utf-8")),
        settings=load_settings(root / "config/resume.yaml"),
        out_dir=args.out.resolve(), root=root, max_pages=args.max_pages,
    )
    print(json.dumps(result.report, indent=2, ensure_ascii=False))
    return result.report


if __name__ == "__main__":
    main()
