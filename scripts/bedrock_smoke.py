"""One real Bedrock call through the production path: credentials, the global Haiku profile from
models.yaml, tool-use structured output, the budget guard and a ledger row with its cost.

    python scripts/bedrock_smoke.py            # billed call (well under $0.01); run it again: cache hit, $0
    python scripts/bedrock_smoke.py --fresh    # add a nonce so the call bypasses the prompt cache
    jobhunt cost --days 1                      # the row shows up in the ledger report
"""
from __future__ import annotations

import argparse
import secrets
import sys

from botocore.exceptions import NoCredentialsError, NoRegionError
from pydantic import BaseModel, Field

from jobhunt.config import load_all
from jobhunt.llm.budget import Usage, cost_usd
from jobhunt.llm.client import Prompt
from jobhunt.runtime import load_dotenv, open_run


class Capital(BaseModel):
    """The capital city of a country."""
    country: str
    capital: str
    confidence: float = Field(ge=0, le=1)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config-dir", default="config")
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--fresh", action="store_true", help="bypass the prompt cache")
    args = ap.parse_args()

    load_dotenv()
    cfg = load_all(args.config_dir)
    text = "What is the capital of India? Reply by calling the tool."
    if args.fresh:
        text += f" (nonce {secrets.token_hex(4)})"
    with open_run(cfg, data_dir=args.data_dir) as run:
        llm = run.ctx.services["llm"]
        try:
            out = llm.structured("scoring", Prompt(text=text), Capital)
        except (NoCredentialsError, NoRegionError) as exc:
            print(f"AWS not configured ({exc}). Set AWS_PROFILE/AWS_REGION in .env (see .env.example).")
            return 2
        row = llm.ledger.calls_since(run.started_at)[-1]
        run.write_manifest([], command="bedrock_smoke")

    print(f"result:  {out.model_dump()}")
    print(f"ledger:  model={row.model} in={row.input_tokens} out={row.output_tokens} "
          f"cache_read={row.cache_read_tokens} cached={row.cached} cost=${row.cost_usd:.6f}")
    expected = cost_usd(cfg.models.scoring, Usage(row.input_tokens, row.output_tokens, row.cache_read_tokens,
                                                  row.cache_write_tokens))
    sane = row.cost_usd == 0 if row.cached else (0 < row.cost_usd < 0.01 and abs(row.cost_usd - expected) < 1e-12)
    print("cost:    " + ("sane" if sane else f"SUSPICIOUS (expected ${expected:.6f}, < $0.01)"))
    return 0 if sane else 1


if __name__ == "__main__":
    sys.exit(main())
