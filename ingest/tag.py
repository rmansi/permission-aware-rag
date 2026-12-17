"""Stage 2a: give every page an access level (public, employee or manager).
Run from the project root:  python ingest/tag.py

The real handbook is fully public. These levels are made up for this project,
so we can test that people only ever see pages they are allowed to see.
"""
import json
from collections import Counter, defaultdict
from pathlib import Path

INPUT = Path("data/pages.jsonl")
OUTPUT = Path("data/pages_tagged.jsonl")
PREFIX = "content/handbook/"

# Lowest to highest. Each role also sees every level before its own.
LEVELS = ["public", "employee", "manager"]

# The level for each top-level folder.
SECTION_LEVELS = {
    "public": [
        "root", "about", "alliances", "communication", "company", "hiring",
        "job-description-library", "marketing", "product", "resellers",
    ],
    "employee": [
        "business-technology", "customer-experience", "engineering",
        "enterprise-data", "entity", "eta", "finance", "it",
        "labor-and-employment-notices", "legal", "people-group",
        "people-policies", "product-development", "sales", "security",
        "solutions-architects", "support", "tools-and-tips", "total-rewards",
        "upstream-studios",
    ],
    "manager": ["acquisitions", "board-meetings", "ceo", "eba", "leadership"],
}

# Exceptions inside a section. The longest matching path wins.
# "a/b" matches the page a/b.md and everything in the folder a/b/.
PATH_LEVELS = {
    "company/infrastructure-standards": "employee",
    "company/working-groups": "employee",
    "company/offsite": "manager",
    "hiring/conducting-a-gitlab-interview": "employee",
    "hiring/interviewing": "employee",
    "hiring/referral-operations": "employee",
    "hiring/talent-acquisition-framework": "manager",
    # Guides for managers, and HR topics kept outside the people-group section.
    "engineering/devops/create/engineering-managers": "manager",
    "engineering/devops/create/talent-assessments": "manager",
    "engineering/infrastructure-platforms/processes/calibration": "manager",
    "engineering/workflow/development-processes/talent-assessment": "manager",
    "product/product-leaders": "manager",
    "solutions-architects/sa-manager": "manager",
    "support/managers": "manager",
    "finance/authorization-matrix": "manager",
    "finance/financial-planning-and-analysis": "manager",
    "finance/internal-audit": "manager",
    "finance/sales-comp-plan": "manager",
    "people-group/offboarding": "manager",
    "people-group/organizational-change-management": "manager",
    "people-group/people-business-partners": "manager",
    "people-group/people-compliance": "manager",
    "people-group/people-ops-tech-analytics": "manager",
    "people-group/promotions-transfers": "manager",
    "people-group/quarterly-talent-review": "manager",
    "people-group/talent-assessment": "manager",
    "people-group/team-member-relations": "manager",
    "total-rewards/compensation": "manager",
}

SECTION_TO_LEVEL = {s: level for level, names in SECTION_LEVELS.items() for s in names}


def access_level(path: str, section: str) -> tuple[str, str]:
    """Return (level, the rule that decided it). Unknown sections are an error."""
    page = path.removeprefix(PREFIX).removesuffix(".md")
    matches = [rule for rule in PATH_LEVELS if page == rule or page.startswith(rule + "/")]
    if matches:
        rule = max(matches, key=len)
        return PATH_LEVELS[rule], rule
    if section not in SECTION_TO_LEVEL:
        raise SystemExit(f"No access level for section '{section}' ({path}). Add it to SECTION_LEVELS.")
    return SECTION_TO_LEVEL[section], section


def rule_level(path: str) -> str:
    """The level these rules give a page. Checks use this instead of the level
    stored in the database, or a wrongly stored level could hide a leak."""
    parts = path.removeprefix(PREFIX).split("/")
    return access_level(path, parts[0] if len(parts) > 1 else "root")[0]


def main() -> None:
    if not INPUT.exists():
        raise SystemExit(f"Can't find {INPUT}. Run python ingest/collect.py first.")

    with INPUT.open(encoding="utf-8") as f:
        pages = [json.loads(line) for line in f]

    # Tag everything before writing, so an error never leaves a half-written file.
    counts, used_rules, by_section = Counter(), set(), defaultdict(Counter)
    for page in pages:
        level, rule = access_level(page["path"], page["section"])
        page["access_level"] = level
        counts[level] += 1
        used_rules.add(rule)
        by_section[page["section"]][level] += 1

    # A misspelled rule would silently leave private pages open, so stop on it.
    unused = (set(PATH_LEVELS) | set(SECTION_TO_LEVEL)) - used_rules
    if unused:
        raise SystemExit(f"These rules match no pages (typo or moved page?): {sorted(unused)}")

    with OUTPUT.open("w", encoding="utf-8") as out:
        for page in pages:
            out.write(json.dumps(page, ensure_ascii=False) + "\n")

    print(f"{'section':32}" + "".join(f"{level:>10}" for level in LEVELS))
    for section, c in sorted(by_section.items(), key=lambda item: -sum(item[1].values())):
        print(f"{section:32}" + "".join(f"{c[level]:>10}" for level in LEVELS))
    print(f"{'TOTAL':32}" + "".join(f"{counts[level]:>10}" for level in LEVELS))

    print()
    visible = 0
    for level in LEVELS:
        visible += counts[level]
        print(f"A {level} user can see {visible} pages")
    print(f"Saved {len(pages)} pages to {OUTPUT}")


if __name__ == "__main__":
    main()
