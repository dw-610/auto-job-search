from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PROFILE_DIR = Path("profile")


@dataclass(frozen=True)
class Profile:
    resume_filename: str
    resume_text: str
    goals_text: str
    hash: str  # 16-char sha256 prefix


def _find_resume(profile_dir: Path) -> Path:
    txts = sorted(profile_dir.glob("*.txt"))
    if not txts:
        raise FileNotFoundError(
            f"no text resume found in {profile_dir}/ "
            f"(expected exactly one *.txt file)"
        )
    if len(txts) > 1:
        raise ValueError(
            f"multiple .txt files in {profile_dir}/: {[p.name for p in txts]}; "
            f"keep one resume .txt in the directory"
        )
    return txts[0]


def load_profile(profile_dir: Path | str = DEFAULT_PROFILE_DIR) -> Profile:
    d = Path(profile_dir)
    if not d.is_dir():
        raise FileNotFoundError(f"profile directory not found: {d}")

    resume_path = _find_resume(d)
    resume_text = resume_path.read_text(encoding="utf-8")

    goals_path = d / "goals.md"
    if not goals_path.exists():
        raise FileNotFoundError(
            f"{goals_path} not found — start from the template "
            f"(re-run `job_search rank` after editing)"
        )
    goals_text = goals_path.read_text(encoding="utf-8")

    h = hashlib.sha256()
    h.update(resume_text.encode("utf-8"))
    h.update(b"\x00")
    h.update(goals_text.encode("utf-8"))
    digest = h.hexdigest()[:16]

    return Profile(
        resume_filename=resume_path.name,
        resume_text=resume_text,
        goals_text=goals_text,
        hash=digest,
    )
