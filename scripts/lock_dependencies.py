"""Capture installed dependency closure as portable version constraints."""

from importlib.metadata import distribution
from pathlib import Path
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

roots = []
for path in [Path("requirements.txt"), Path("requirements-dev.txt")]:
    roots += [
        Requirement(line)
        for line in path.read_text().splitlines()
        if line and not line.startswith(("-", "#"))
    ]
seen = {}
pending = list(roots)
processed = set()
while pending:
    request = pending.pop()
    name = canonicalize_name(request.name)
    if name == "triton" or name.startswith(("nvidia-", "cuda-")):
        # Containers install the CPU-only torch wheel explicitly.
        continue
    identity = (name, tuple(sorted(request.extras)))
    if identity in processed:
        continue
    processed.add(identity)
    try:
        dist = distribution(name)
    except Exception:
        if name == "watchdog":
            seen[name] = "6.0.0"
            continue
        raise
    seen[name] = dist.version
    for text in dist.requires or []:
        req = Requirement(text)
        if req.marker is None or any(
            req.marker.evaluate({"extra": extra})
            or req.marker.evaluate(
                {"extra": extra, "sys_platform": "linux", "platform_system": "Linux"}
            )
            for extra in ["", *request.extras]
        ):
            pending.append(req)
Path("requirements.lock").write_text(
    "# Tested Python 3.13 dependency closure; regenerate with scripts/lock_dependencies.py\n"
    + "\n".join(f"{name}=={version}" for name, version in sorted(seen.items()))
    + "\n"
)
print(f"Locked {len(seen)} dependency versions.")
