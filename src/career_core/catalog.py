"""Optional starter boards for the technology-focused development edition."""
from .discovery import SourceSpec


# Public career boards checked through their documented published-job APIs.
# Choosing a board is an explicit local preference. These are never searched
# just because the application was installed.
_TECHNOLOGY_BOARDS = (
    ("Cloudflare", "greenhouse", "cloudflare"),
    ("Datadog", "greenhouse", "datadog"),
    ("Reddit", "greenhouse", "reddit"),
    ("GitLab", "greenhouse", "gitlab"),
    ("Anthropic", "greenhouse", "anthropic"),
    ("Stripe", "greenhouse", "stripe"),
    ("Zoox", "lever", "zoox"),
    ("Ashby", "ashby", "Ashby"),
    ("Linear", "ashby", "linear"),
    ("Ramp", "ashby", "ramp"),
    ("Notion", "ashby", "notion"),
)


def starter_boards() -> list[dict]:
    return [{"company": company, "provider": provider, "board": board, "url": SourceSpec(provider, board).url}
            for company, provider, board in _TECHNOLOGY_BOARDS]
