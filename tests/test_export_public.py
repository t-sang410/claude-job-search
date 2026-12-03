from tools import export_public as ep


def test_repo_name_comes_from_pyproject():
    assert ep.repo_name() == "claude-job-search"


def test_own_repo_name_is_not_a_leak_in_any_spelling():
    for v in ("Claude Job Search", "claude-job-search", "claude_job_search", " CLAUDE JOB SEARCH "):
        assert ep.is_repo_name(v)
    for v in ("Claude Job", "claude-job-search-private", "Jordan Lee"):
        assert not ep.is_repo_name(v)


def test_refresh_keeps_git_and_installed_deps():
    assert {".git", "node_modules", ".venv"} <= ep.KEEP_ON_REFRESH
