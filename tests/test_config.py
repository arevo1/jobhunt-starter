"""Config: strict schemas (SPEC §6) and plugin names that must resolve in the registry."""
import hashlib
import shutil

import pytest
import yaml
from pydantic import ValidationError

from jobhunt.config import ConfigError, ModelsConfig, Profile, load_all
from jobhunt.core.registry import register

# Verbatim from SPEC §6: the schema must accept the spec's own example.
SPEC_PROFILE = r"""
search:
  queries: ["data scientist", "machine learning engineer", "applied scientist", "deep learning"]
  india_locations: ["Hyderabad", "Bengaluru", "India"]
  remote_global: true
  hours_old: 48
  results_per_query: 50
filters:
  exclude_title_keywords: ["intern", "principal", "director", "staff", "sales"]
  exclude_companies: []
  exclude_description_patterns:
    - "\\bUS[- ]only\\b"
    - "must be (legally )?authorized to work in the (US|United States)"
    - "security clearance"
  min_years_cap: 6
  pay_floor_inr_lpa: null
ranking:
  keep_top_n_for_llm: 40
scoring:
  shortlist_threshold: 70
  max_drafts_per_day: 5
  rubric_weights: {role_fit: 0.35, stack_match: 0.25, seniority_fit: 0.15, remote_fit: 0.15, growth_dl: 0.10}
budget:
  daily_usd_cap: 0.50
digest:
  to: "me@example.com"
  top_n: 10
  notifiers: [email]
pipeline:
  stages: [scrape, filter, rank, score, tailor, draft, digest]
search_sources: [jobspy, remotive, remoteok, himalayas]
features:
  llm_bullet_suggest: false
"""

SPEC_MODELS = """
scoring: {id: "<global Haiku 4.5 profile id>", input_per_m: 1.00, output_per_m: 5.00, cache_read_per_m: 0.10}
drafting: {id: "<global Sonnet profile id>", input_per_m: 3.00, output_per_m: 15.00, cache_read_per_m: 0.30}
embedding: {id: "amazon.titan-embed-text-v2:0", input_per_m: 0.02}
"""


@pytest.fixture
def cfg_dir(root, tmp_path):
    shutil.copytree(root / "config", tmp_path / "config")
    return tmp_path / "config"


def edit(path, change):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_spec_examples_validate():
    p = Profile.model_validate(yaml.safe_load(SPEC_PROFILE))
    assert p.pipeline.stages[0] == "scrape" and p.budget.daily_usd_cap == 0.5
    m = ModelsConfig.model_validate(yaml.safe_load(SPEC_MODELS))
    assert m.embedding.output_per_m == 0 and m.provider == "bedrock"


def test_shipped_config_loads_and_is_hashed(root):
    cfg = load_all(root / "config")
    assert cfg.models.scoring.id.startswith("global.")        # SPEC §3: global profile, never in.anthropic...
    assert cfg.resume.renderers == ["typst", "markdown"]
    assert len(cfg.bank.bullets()) > 0
    for name in ["profile.yaml", "models.yaml", "resume.yaml", "resume_bank.yaml", "aliases.yaml"]:
        assert cfg.file_hashes[name] == hashlib.sha256((root / "config" / name).read_bytes()).hexdigest()


def test_typo_in_key_fails_loudly(cfg_dir):
    edit(cfg_dir / "profile.yaml", lambda d: d["budget"].update(daily_usd_capp=1))
    with pytest.raises(ConfigError, match=r"profile\.yaml[\s\S]*daily_usd_capp"):
        load_all(cfg_dir)


def test_unknown_stage_plugin_fails_loudly(cfg_dir):
    edit(cfg_dir / "profile.yaml", lambda d: d["pipeline"].update(stages=["scrapee"]))
    with pytest.raises(ConfigError, match=r"pipeline\.stages: 'scrapee' is not a registered stage plugin"):
        load_all(cfg_dir)


def test_every_unknown_plugin_is_reported_at_once(cfg_dir):
    edit(cfg_dir / "profile.yaml", lambda d: (d.update(search_sources=["linkdin"]),
                                              d["digest"].update(notifiers=["telegrm"])))
    edit(cfg_dir / "resume.yaml", lambda d: d.update(renderers=["typst", "docxx"]))
    with pytest.raises(ConfigError) as err:
        load_all(cfg_dir)
    msg = str(err.value)
    assert "'linkdin' is not a registered source" in msg
    assert "'telegrm' is not a registered notifier" in msg
    assert "resume.yaml renderers: 'docxx' is not a registered renderer" in msg


def test_registered_plugin_is_accepted_by_config_alone(cfg_dir):
    @register("stage", "test_config_stage")
    class _Stage:
        name = "test_config_stage"

    edit(cfg_dir / "profile.yaml", lambda d: d["pipeline"].update(stages=["test_config_stage"]))
    assert load_all(cfg_dir).profile.pipeline.stages == ["test_config_stage"]


def test_bad_regex_and_bad_weights_fail():
    data = yaml.safe_load(SPEC_PROFILE)
    data["filters"]["exclude_description_patterns"] = ["(unclosed"]
    with pytest.raises(ValidationError, match="unclosed"):
        Profile.model_validate(data)
    data = yaml.safe_load(SPEC_PROFILE)
    data["scoring"]["rubric_weights"]["role_fit"] = 0.9
    with pytest.raises(ValidationError, match="sum to 1"):
        Profile.model_validate(data)


def test_unknown_model_key_is_rejected(root):
    with pytest.raises(KeyError, match="scoring"):
        load_all(root / "config").models.spec("scorer")
