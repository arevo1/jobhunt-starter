"""Typed settings for profile.yaml and models.yaml (SPEC §6), plus load_all(), the one place that
loads every config file and checks that each plugin name it mentions is registered.

Every model forbids unknown keys, so a typo fails loudly instead of silently using a default."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jobhunt.core import registry
from jobhunt.resume.bank import Bank, load_bank
from jobhunt.resume.engine import check_bank_vocabulary
from jobhunt.resume.matching import Vocabulary
from jobhunt.resume.settings import ResumeSettings, load_settings

PLUGIN_KINDS = ["stage", "source", "notifier", "renderer", "transform", "validator", "drop_step"]


class ConfigError(ValueError):
    """Invalid or inconsistent configuration. The message names the file and the offending entry."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- profile.yaml ------------------------------------------------------------------------------------

class Search(_Strict):
    queries: list[str] = Field(min_length=1)
    india_locations: list[str] = []
    remote_global: bool = True
    hours_old: int = Field(48, gt=0)
    results_per_query: int = Field(50, gt=0)


class Filters(_Strict):
    exclude_title_keywords: list[str] = []
    exclude_companies: list[str] = []
    exclude_description_patterns: list[str] = []      # case-insensitive regex
    min_years_cap: int | None = 6
    pay_floor_inr_lpa: float | None = None

    @field_validator("exclude_description_patterns")
    @classmethod
    def _compiles(cls, patterns: list[str]) -> list[str]:
        for p in patterns:
            try:
                re.compile(p, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(f"bad regex {p!r}: {exc}") from None
        return patterns


class Ranking(_Strict):
    keep_top_n_for_llm: int = Field(40, gt=0)


class RubricWeights(_Strict):
    role_fit: float = Field(ge=0)
    stack_match: float = Field(ge=0)
    seniority_fit: float = Field(ge=0)
    remote_fit: float = Field(ge=0)
    growth_dl: float = Field(ge=0)

    @model_validator(mode="after")
    def _sums_to_one(self) -> RubricWeights:
        if abs(sum(self.model_dump().values()) - 1) > 1e-6:
            raise ValueError("rubric_weights must sum to 1")
        return self


class Scoring(_Strict):
    shortlist_threshold: int = Field(70, ge=0, le=100)
    max_drafts_per_day: int = Field(5, ge=0)
    rubric_weights: RubricWeights


class BudgetLimits(_Strict):
    daily_usd_cap: float = Field(ge=0)


class Digest(_Strict):
    to: str
    top_n: int = Field(10, gt=0)
    notifiers: list[str] = []                          # notifier plugins, in order


class Pipeline(_Strict):
    stages: list[str] = []                             # stage plugins, in order


class Features(_Strict):
    llm_bullet_suggest: bool = False


class Profile(_Strict):
    search: Search
    filters: Filters = Filters()
    ranking: Ranking = Ranking()
    scoring: Scoring
    budget: BudgetLimits
    digest: Digest
    pipeline: Pipeline = Pipeline()
    search_sources: list[str] = []                     # source plugins
    features: Features = Features()


# --- models.yaml -------------------------------------------------------------------------------------

ModelKey = Literal["scoring", "drafting", "embedding"]


class ModelSpec(_Strict):
    id: str = Field(min_length=1)
    input_per_m: float = Field(ge=0)                   # USD per million tokens
    output_per_m: float = Field(0, ge=0)
    cache_read_per_m: float = Field(0, ge=0)
    cache_write_per_m: float | None = Field(None, ge=0)   # None = 1.25 × input (Anthropic 5-minute cache write)
    max_output_tokens: int = Field(2048, gt=0)
    tool_choice: Literal["tool", "auto"] = "tool"      # "auto" for models that reject forced tool use


class ModelsConfig(_Strict):
    provider: str = "bedrock"
    region: str | None = None
    scoring: ModelSpec
    drafting: ModelSpec
    embedding: ModelSpec

    def spec(self, key: str) -> ModelSpec:
        if key not in ("scoring", "drafting", "embedding"):
            raise KeyError(f"no model {key!r} in models.yaml; expected scoring, drafting or embedding")
        return getattr(self, key)


# --- everything together ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AppConfig:
    profile: Profile
    models: ModelsConfig
    resume: ResumeSettings
    bank: Bank
    vocab: Vocabulary
    config_dir: Path
    file_hashes: dict[str, str]                        # file name → sha256, for the run manifest

    def plugin_refs(self) -> list[tuple[str, str, list[str]]]:
        """(where it is configured, plugin kind, names) for every plugin list in config."""
        p, r = self.profile, self.resume
        return [
            ("profile.yaml pipeline.stages", "stage", p.pipeline.stages),
            ("profile.yaml search_sources", "source", p.search_sources),
            ("profile.yaml digest.notifiers", "notifier", p.digest.notifiers),
            ("resume.yaml transforms", "transform", r.transforms),
            ("resume.yaml validators", "validator", r.validators),
            ("resume.yaml drop_steps", "drop_step", r.drop_steps),
            ("resume.yaml renderers", "renderer", r.renderers),
        ]


def _strict_yaml(model: type[BaseModel]):
    return lambda path: model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def _load(path: Path, loader):
    try:
        return loader(path)
    except FileNotFoundError:
        raise ConfigError(f"missing config file {path}") from None
    except (ValueError, yaml.YAMLError) as exc:        # ValueError includes pydantic.ValidationError
        raise ConfigError(f"{path.name}: {exc}") from None


def check_plugins(cfg: AppConfig) -> None:
    errors = [f"{where}: {n!r} is not a registered {kind} plugin; registered: {registry.names(kind)}"
              for where, kind, names in cfg.plugin_refs() for n in names if n not in registry.names(kind)]
    if errors:
        raise ConfigError("unknown plugin name(s):\n  " + "\n  ".join(errors))


def load_all(config_dir: Path | str = "config") -> AppConfig:
    """Load and cross-check every config file. Raises ConfigError naming each problem."""
    from jobhunt import plugins  # noqa: F401  (registration happens on import)

    d = Path(config_dir)
    bank = _load(d / "resume_bank.yaml", load_bank)
    vocab = _load(d / "aliases.yaml", Vocabulary.load)
    try:
        check_bank_vocabulary(bank, vocab)
    except ValueError as exc:
        raise ConfigError(f"resume_bank.yaml: {exc}") from None
    cfg = AppConfig(
        profile=_load(d / "profile.yaml", _strict_yaml(Profile)),
        models=_load(d / "models.yaml", _strict_yaml(ModelsConfig)),
        resume=_load(d / "resume.yaml", load_settings),
        bank=bank,
        vocab=vocab,
        config_dir=d,
        file_hashes={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*.yaml"))},
    )
    check_plugins(cfg)
    return cfg
