"""Capture private, temporary code candidates and verify the complete frozen live benchmark."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .capture_hybrid_fusion import ARCHIVE, live
else:
    from capture_hybrid_fusion import ARCHIVE, live


async def capture(project: str, repo: Path, artifact: Path, dest: Path) -> None:
    with artifact.open("rb") as stream:
        fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
    if fingerprint != live.ARTIFACT_SHA:
        raise ValueError("Artifact changed")
    if not dest.is_dir() or live.ROOT in dest.resolve().parents or dest.resolve() == live.ROOT:
        raise ValueError("Use a private temporary directory outside this checkout")
    frozen = json.loads((ARCHIVE / f"{project}.json").read_bytes())
    samples = []

    async def save(runtime, audit, name, source, case, arms):
        # Every arm must refer to one verified publication. Never send source text to the comparator.
        if len({row["run_id"] for rows in arms.values() for row in rows}) != 1:
            raise ValueError("Mixed publications")
        samples.append(
            {
                "id": case["id"],
                "rows": arms["pool"],
                "anchors": [live.anchor_line(name, source, t) for t in case["targets"]],
            }
        )

    with TemporaryDirectory(prefix="rust-capture-") as tmp:
        result = await live.benchmark(project, repo, fingerprint, Path(tmp), [], observe=save)
    if result != frozen:
        raise ValueError("Live benchmark differs from the archived reference")
    with (dest / f"{project}.jsonl").open("x") as handle:
        for sample in samples:
            print(json.dumps(sample, allow_nan=False), file=handle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, choices=live.LANGUAGES)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(capture(args.project, args.repo, args.artifact, args.directory))
