from __future__ import annotations

import pytest

from tools import hunt_filter as hf

TIERS = {hf.norm_company(n): t for n, t in {
    "Google": "top", "Shopify": "local", "Intel": "known", "HSBC": "known", "Tiny Startup": None,
}.items() if t}


def ev(title, location, company="Tiny Startup", jd=""):
    return hf.evaluate({"title": title, "location": location, "company": company, "jd_text": jd}, tiers=TIERS)


@pytest.mark.parametrize("loc,region", [
    ("Vancouver, BC", "vancouver"),
    ("Toronto, ON; New York, NY", "toronto"),
    ("Remote - Canada", "canada_remote"),
    ("Waterloo, Ontario, Canada", "canada_other"),
    ("Hong Kong", "hk"),
    ("San Francisco, CA", "us"),
    ("Seattle, WA; Vancouver, British Columbia", "vancouver"),
    ("Remote", "remote_unspecified"),
    ("London, UK", "europe"),
    ("Singapore", "asia_pacific"),
    ("Lima, Peru", "other"),
])
def test_regions(loc, region):
    assert hf.classify_region(loc) == region


@pytest.mark.parametrize("title,reason", [
    ("Software Engineering Intern", None),
    ("Data Science Co-op (8 months)", None),
    ("Machine Learning Internship - Summer 2027", None),
    ("Software Engineer", "not_internship"),
    ("Marketing Intern", "title_rejected"),
    ("PhD Research Intern, ML", "title_rejected"),
    ("Mechanical Engineering Co-op", "title_rejected"),
    ("Office Assistant Intern", "not_technical"),
])
def test_titles(title, reason):
    assert hf.title_check(title) == reason


def test_vancouver_any_company_passes():
    v = ev("Software Developer Co-op", "Vancouver, BC")
    assert v.passed and v.region == "vancouver" and v.tier is None


def test_us_unlisted_company_rejected():
    v = ev("Software Engineering Intern", "Austin, TX")
    assert not v.passed and v.reason.startswith("tier_rule")


def test_us_top_company_passes():
    assert ev("Software Engineering Intern, Summer 2027", "Mountain View, CA", company="Google LLC").passed


def test_us_known_company_needs_sponsorship_line():
    assert not ev("Data Intern", "Hillsboro, OR", company="Intel").passed
    assert ev("Data Intern", "Hillsboro, OR", company="Intel", jd="Visa sponsorship is available for this role.").passed


def test_us_no_sponsorship_rejected_even_for_top():
    v = ev("Software Engineering Intern", "New York, NY", company="Google",
           jd="We will not sponsor work visas for this position.")
    assert not v.passed and v.reason.startswith("no_sponsorship")


def test_canada_no_sponsorship_line_is_ignored():
    assert ev("Software Engineering Intern", "Toronto, ON", jd="We are unable to sponsor visas.").passed


def test_citizenship_required_rejected():
    v = ev("Software Developer Co-op", "Ottawa, ON", company="Shopify",
           jd="Applicants must be Canadian citizens or permanent residents.")
    assert not v.passed and v.reason.startswith("citizenship_required")


def test_citizenship_preferred_passes():
    assert ev("Software Developer Co-op", "Vancouver, BC",
              jd="Canadian citizens or permanent residents are preferred.").passed


def test_past_term_rejected_unless_2027_mentioned():
    assert not ev("Software Engineering Intern - Summer 2026", "Vancouver, BC").passed
    assert ev("Software Intern", "Vancouver, BC", jd="Fall 2026 applications closed; now hiring for Summer 2027.").passed


def test_hk_needs_known_company():
    assert not ev("Software Engineering Intern", "Hong Kong").passed
    assert ev("Software Engineering Intern", "Hong Kong", company="HSBC").passed


def test_norm_company_strips_suffixes():
    assert hf.norm_company("Google LLC") == hf.norm_company("google")
    assert hf.norm_company("AT&T Inc.") == hf.norm_company("AT and T")


@pytest.mark.parametrize("jd", [
    "Citizenship Requirement: Canadian & Permanent Residents Only.",
    "Citizenship Requirement: Canadian Citizens and Permanent Residents",   # SCOPE field, no "only"
    "Citizenship Requirement: Canadian citizens, PRs and refugees",
    "Must be a Canadian citizen or PR.",
    "Must be a PR of Canada.",
    "Open to Canadian citizens and permanent residents.",
    "This position is restricted to Canadian PRs.",
])
def test_citizenship_pr_phrasings_rejected(jd):
    v = ev("Software Developer Co-op", "Vancouver, BC", jd=jd)
    assert not v.passed and v.reason.startswith("citizenship_required"), jd


@pytest.mark.parametrize("jd", [
    "Citizenship Requirement: N/A",
    "Citizenship Requirement: None",
    "Citizenship Requirement: Canadian citizens preferred",
    "Canadian citizens and permanent residents will be given preference.",
    "Open to Canadian citizens, permanent residents and international students on a study permit.",
    "Must be legally eligible to work in Canada.",
    "We review PRs daily and you must write tests for every PR.",   # pull requests, not residency
    "Our team may apply for Student Work Placement Program funding if eligible.",
])
def test_non_blocking_phrasings_pass(jd):
    assert ev("Software Developer Co-op", "Vancouver, BC", jd=jd).passed, jd


@pytest.mark.parametrize("title,jd", [
    ("Software Developer Co-op", "This role is funded through the Student Work Placement Program (SWPP)."),
    ("Software Developer Co-op", "Applicants must be eligible for the Canada Summer Jobs wage subsidy."),
    ("QA Tester co-op - DigiBC Work Placement", "Test our apps."),
])
def test_citizen_only_subsidy_programs_rejected(title, jd):
    v = ev(title, "Vancouver, BC", jd=jd)
    assert not v.passed and v.reason.startswith("subsidy_program"), (title, jd)


def test_any_status_with_valid_permit_passes():
    jd = ("What You Bring to the Role:\nPython and Java\nThe successful student must remain enrolled and be legally "
          "eligible to work in Canada (citizen, permanent resident, or valid permit).\nWhat You'll Gain:")
    assert ev("Full Stack Software Developer Intern", "Toronto, ON", jd=jd).passed


@pytest.mark.parametrize("jd", [
    "Must be a U.S. citizen or green card holder.",
    "Applicants must be U.S. Persons as defined by ITAR.",
    "This position requires access to export-controlled information; candidates must be a U.S. person.",
    "Due to ITAR, this role is only open to US persons.",
    "Sponsorship (per Simplify): U.S. Citizenship is Required",
])
def test_us_citizen_and_us_person_rejected(jd):
    v = ev("Software Engineering Intern", "Seattle, WA", company="Google", jd=jd)
    assert not v.passed and v.reason.startswith("citizenship_required"), jd


@pytest.mark.parametrize("jd", [
    "Experience with ITAR compliance is required.",
    "Must be currently authorized to work in the US.",       # CPT can cover this; agent judges it
    "Open to students on F-1 visa with CPT/OPT.",
])
def test_us_non_blocking_phrasings_pass(jd):
    assert ev("Software Engineering Intern", "Seattle, WA", company="Google", jd=jd).passed, jd


def test_abbreviations_do_not_split_sentences():
    assert hf._sentences("Must be a U.S. citizen. Work at Acme Inc. today, e.g. on Monday.\nNext") == [
        "Must be a U.S. citizen.", "Work at Acme Inc. today, e.g. on Monday.", "Next"]


@pytest.mark.parametrize("jd", [
    "This position may require access to information protected under U.S. export control laws.",
    "This offer of employment is contingent upon the applicant being eligible to access U.S. export-controlled technology.",
])
def test_hedged_export_control_lines_pass(jd):
    assert ev("Software Engineering Intern", "Toronto, ON", jd=jd).passed, jd


def test_export_controlled_role_restricted_to_us_persons_rejected():
    jd = "This role is ITAR-restricted and requires access to export-controlled data only."
    assert not ev("Software Engineering Intern", "Seattle, WA", company="Google", jd=jd).passed


def test_nationality_dependent_export_clause_passes():
    jd = ("Due to U.S. export laws, including those codified in the U.S. Export Administration Regulations (EAR), "
          "the Company is required to ensure compliance with these laws when transferring technology to nationals "
          "of certain countries (such as EAR Country Groups D:1, E1, and E2).")
    assert ev("AI Software Intern", "Toronto, ON", jd=jd).passed


@pytest.mark.parametrize("loc,region", [
    ("Dublin, IRL", "europe"), ("London, England, GBR", "europe"), ("Zürich, Switzerland", "europe"),
    ("Poland, Gdansk", "europe"), ("DE - Frankfurt, Germany", "europe"), ("UK, Cambridge", "europe"),
    ("Cambridge, MA", "us"), ("Dublin, CA", "us"), ("London, ON", "canada_other"),
    ("London, United Kingdom; New York, NY, United States", "us"),   # US preferred over Europe
    ("Remote - UK", "europe"),
])
def test_europe_region(loc, region):
    assert hf.classify_region(loc) == region


def test_europe_uses_top_or_sponsored_rule():
    assert ev("Software Engineer Intern", "Dublin, IRL", company="Google").passed
    v = ev("Software Engineer Intern", "Dublin, IRL", company="Tiny Startup")
    assert not v.passed and "region=europe" in v.reason


@pytest.mark.parametrize("loc,region", [
    ("Tokyo, Japan", "asia_pacific"), ("Shibuya, Tokyo", "asia_pacific"), ("Seoul, South Korea", "asia_pacific"),
    ("Taipei, Taiwan", "asia_pacific"), ("Sydney NSW, Australia", "asia_pacific"), ("Auckland, New Zealand", "asia_pacific"),
    ("Bengaluru, India", "asia_pacific"),
    ("Sydney, NS", "canada_other"), ("Perth, ON", "canada_other"), ("Melbourne, FL", "us"),
    ("Hong Kong", "hk"), ("Tokyo, Japan; Vancouver, BC", "vancouver"),
])
def test_asia_pacific_region(loc, region):
    assert hf.classify_region(loc) == region


def test_scope_posting_abroad_skips_tier_gate():
    row = {"title": "Software Developer", "company": "Tiny Tokyo Startup", "location": "Tokyo, Japan",
           "jd_text": "Build our web app in TypeScript.", "source": "scope"}
    v = hf.evaluate(row, tiers={})
    assert v.passed and v.region == "asia_pacific"
    # the same posting from a GitHub list is still gated
    assert not hf.evaluate(dict(row, source="vansh", title="Software Developer Intern"), tiers={}).passed


def test_scope_posting_abroad_still_checks_eligibility():
    base = {"title": "Software Developer", "company": "Tiny Tokyo Startup", "location": "Tokyo, Japan", "source": "scope"}
    assert not hf.evaluate(dict(base, jd_text="Applicants must be Japanese citizens."), tiers={}).passed
    v = hf.evaluate(dict(base, jd_text="We are unable to sponsor work visas."), tiers={})
    assert not v.passed and v.reason.startswith("no_sponsorship")


@pytest.mark.parametrize("jd", [
    "Visa support is provided for international hires.",
    "We provide visa support and relocation assistance.",
    "We will sponsor your work visa.",
    "Relocation and visa support included.",
    "We will apply for a Certificate of Eligibility on your behalf.",
    "This internship is open to international students.",
    "Working holiday visa holders are welcome to apply.",
])
def test_overseas_sponsorship_phrases(jd):
    assert hf.offers_sponsorship(jd)
    assert ev("Software Engineering Intern", "Tokyo, Japan", company="Shopify", jd=jd).passed  # known tier


def test_silent_known_company_abroad_is_filtered():
    v = ev("Software Engineering Intern", "Tokyo, Japan", company="Shopify", jd="Build things.")
    assert not v.passed and "region=asia_pacific" in v.reason


@pytest.mark.parametrize("loc", ["東京都中央区", "Tokyo, Japan (MJHQ)", "Nihombashi, Tokyo"])
def test_japan_locations(loc):
    assert hf.classify_region(loc) == "asia_pacific"


def test_woven_intern_in_tokyo_passes():
    row = {"title": "Applied Machine Learning Engineer (Internship)", "location": "Tokyo",
           "company": "Woven by Toyota", "jd_text": "Visa support will be provided."}
    v = hf.evaluate(row)  # real companies.yaml tiers
    assert v.passed and v.tier == "top" and v.region == "asia_pacific"
