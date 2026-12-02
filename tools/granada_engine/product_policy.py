"""Owner-approved scope, independent of model/provider choice.

This checks canonical task repository names. The final production cutover
must separately verify checkout identity against the authority registry.
"""


def blocked_reason(repository):
    if not isinstance(repository, str) or not repository.strip():
        return "Missing repository identity; review required"
    name = repository.strip().casefold().rsplit("/", 1)[-1].removesuffix(".git")
    if name in {"granada", "granada-engine", "granada_engine"}:
        return "Granada Engine self-development forbidden; use Orca/GitHub"
    if name in {"louderme", "louderme-releases", "louder-me"}:
        return "LouderMe standby; owner-confirmed pending work required"
    return None
