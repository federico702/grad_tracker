from dataclasses import dataclass, field


@dataclass
class Job:
    """A raw posting as returned by a source adapter (before filtering)."""
    title: str
    url: str
    locations: list = field(default_factory=list)
    ext_id: str = ""
    department: str = ""
    employment: str = ""      # e.g. "Full-Time: New Grad", "Intern", "Full time"
    posted: str = ""          # ISO date when known
    description: str = ""     # plain text, used only for classification
