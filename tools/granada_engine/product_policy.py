"""Owner-approved scope. Admission is not execution or publication authority."""
import re

MASTER = "michels-lab/Michel-Software-Standards"
# Source contract universe; fresh registry membership is checked separately.
SOURCE_APPS = frozenset(("michels-lab/FoamLens", "michels-lab/michel-s-life",
                         "michels-lab/IG-Cleaner-Pro", "michels-lab/LouderMe"))
# Human/chat development review includes the registered ShiftMe app and the
# engine itself. This does NOT expand the runtime/source-contract allowlist.
HUMAN_SOURCE_APPS = SOURCE_APPS | {"michels-lab/ShiftMe", "michels-lab/granada"}
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def registry_index(registry):
    """Reject ambiguous identity before selecting any task."""
    if (not isinstance(registry, dict) or type(registry.get("version")) is not int
            or registry["version"] != 2 or registry.get("authority_repository") != MASTER
            or not isinstance(registry.get("projects"), list)):
        raise ValueError("unexpected app registry authority")
    out = {}
    for row in registry["projects"]:
        if (not isinstance(row, dict) or not isinstance(row.get("repository"), str)
                or not REPO.fullmatch(row["repository"]) or not isinstance(row.get("role"), str)):
            raise ValueError("invalid registry identity")
        key = row["repository"].casefold()
        if key in out:
            raise ValueError("duplicate repository registry identity")
        out[key] = row
    return out


def blocked_reason(repository, registry=None):
    if not isinstance(repository, str) or not repository.strip():
        return "Missing repository identity; review required"
    name = repository.strip().casefold().rsplit("/", 1)[-1].removesuffix(".git")
    if name in {"granada", "granada-engine", "granada_engine"}:
        return "Granada Engine self-development forbidden; use Orca/GitHub"
    if name in {"louderme-releases", "louder-me-releases"}:
        return "LouderMe distribution standby"
    if registry is None:
        # Legacy direct dispatch has no fresh authority context. Preserve its
        # conservative hold; reactivation applies only to registry-bound paths.
        if name in {"louderme", "louder-me"}:
            return "LouderMe requires current master admission"
        return None
    if repository not in SOURCE_APPS:
        return "Repository outside supported source scope"
    row = registry_index(registry).get(repository.casefold())
    if not row or row["repository"] != repository or row["role"] != "application":
        return "Repository not admitted by master"
    if row.get("development_admission", "active") != "active":
        return "Master development admission held"
    return None
