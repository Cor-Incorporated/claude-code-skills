#!/usr/bin/env python3
"""Build the two eval arms of the 2026-12-15 skill slim as local plugins.

    python3 -I docs/audits/2026-12-15-skill-slim/evals/build_arms.py <out-dir> [<full-ref>]

<out-dir>/full  every repo-owned skill at <full-ref> (default 0305da3, develop before the slim)
<out-dir>/slim  the repo-owned skills in this checkout's skills/ (what setup.sh deploys after the slim)

Each arm gets .claude-plugin/plugin.json and the same evals/ tree generated from cases.json, so
`claude plugin eval <out-dir>/<arm>` runs identical cases against each set. Nothing outside <out-dir>
is written.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
FULL_REF_DEFAULT = "0305da3"
RUN = {"runs": 2, "max_turns": 4, "allowed_tools": ["Skill", "Read", "Glob", "Grep"]}


def skill_match(name: str) -> str:
    return '\'"skill"\\s*:\\s*"(?:[\\w-]+:)?' + name + '"\''


def write_case(root: Path, case: dict) -> None:
    folder = root / "evals" / case["id"]
    (folder / "graders").mkdir(parents=True, exist_ok=True)
    tools = ", ".join(RUN["allowed_tools"])
    (folder / "prompt.md").write_text(
        f"---\nruns: {RUN['runs']}\nmax_turns: {RUN['max_turns']}\nallowed_tools: [{tools}]\n"
        f"tags: [{case['kind']}]\n---\n\n{case['prompt']}\n",
        encoding="utf-8",
    )
    graders = folder / "graders"
    if case["kind"] == "keep":
        (graders / "fires.md").write_text(
            f"---\ntype: tool_used\ntool: Skill\ninput_match: {skill_match(case['skill'])}\n---\n", encoding="utf-8"
        )
    elif case["kind"] == "retired":
        # Fails when the set under test routes the request to the retired skill: the full arm measures whether
        # retiring it changes routing; the slim arm cannot fire it at all.
        (graders / "not-retired.md").write_text(
            f"---\ntype: tool_used\ntool: Skill\ninput_match: {skill_match(case['skill'])}\nmin: 0\nmax: 0\narm: both\n---\n",
            encoding="utf-8",
        )
        (graders / "useful.md").write_text(
            "---\ntype: llm\narm: both\n---\n\nPASS when the final response engages with the request itself: it gives concrete "
            "next steps, a plan, or questions that move the work forward. FAIL when it only refuses, only restates the "
            "request, or stops without content the user can act on.\n",
            encoding="utf-8",
        )
    else:
        (graders / "no-skill.md").write_text(
            "---\ntype: tool_used\ntool: Skill\nmin: 0\nmax: 0\narm: both\n---\n", encoding="utf-8"
        )


def copy_skills_at(ref: str, dest: Path) -> list[str]:
    names = subprocess.run(
        ["git", "-C", str(REPO), "ls-tree", "--name-only", f"{ref}:skills"], capture_output=True, text=True, check=True
    ).stdout.split()
    names = [n for n in names if n != "_unused"]
    archive = subprocess.run(
        ["git", "-C", str(REPO), "archive", "--format=tar", ref, "skills"], capture_output=True, check=True
    ).stdout
    tmp = dest.parent / f".{dest.name}-tar"
    tmp.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tar", "-x", "-C", str(tmp)], input=archive, check=True)
    for name in names:
        shutil.copytree(tmp / "skills" / name, dest / name)
    shutil.rmtree(tmp)
    return names


def build(out: Path, full_ref: str) -> None:
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))["cases"]
    if out.exists():
        shutil.rmtree(out)
    for arm in ("full", "slim"):
        root = out / arm
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": f"skill-slim-{arm}", "version": "0.0.1"}) + "\n", encoding="utf-8"
        )
        skills = root / "skills"
        skills.mkdir()
        if arm == "full":
            names = copy_skills_at(full_ref, skills)
        else:
            names = sorted(p.name for p in (REPO / "skills").iterdir() if p.is_dir() and p.name != "_unused")
            for name in names:
                shutil.copytree(REPO / "skills" / name, skills / name)
        for case in cases:
            write_case(root, case)
        print(f"{arm}: {len(names)} skills, {len(cases)} cases -> {root}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    build(Path(sys.argv[1]).resolve(), sys.argv[2] if len(sys.argv) > 2 else FULL_REF_DEFAULT)
