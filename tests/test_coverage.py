"""Mixed postings under space pressure: every must-have the bank can evidence keeps a bullet."""


def test_hybrid_one_page_keeps_every_must_have(run):
    r = run("hybrid_causal_dl", max_pages=1)
    assert r.pages == 1
    assert r.report["must_coverage_ratio"] == "5/5 in experience bullets"
    assert r.report["dropped_for_space"], "the stress test should have forced drops"


def test_leads_survive_drops(run, bank):
    r = run("hybrid_causal_dl", max_pages=1)
    leads = {p.id: p.bullets[0].id for o in bank.experience for p in o.projects}
    for org in r.report["selected"].values():
        for project_id, bullet_ids in org.items():
            assert leads[project_id] in bullet_ids, f"{project_id} lost its lead bullet"


def test_gaps_are_reported_not_hidden(run):
    r = run("dl_remote_mle")
    assert "sequence models" in r.report["gaps"]
    assert r.report["must_coverage"]["sequence models"] == "missing"
