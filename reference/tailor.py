#!/usr/bin/env python3
"""Compatibility shim: `python reference/tailor.py <jd.json> <out_dir> [max_pages]` still works.
The engine lives in src/jobhunt/resume/ (entry point: jobhunt.resume.engine.tailor)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from jobhunt.resume.cli import main

if __name__ == "__main__":
    main(sys.argv[1:])
