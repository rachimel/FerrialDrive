"""공개 저장소 동기화

로컬 브랜치의 새 커밋에서 비공개 경로를 뺀 패치를 만들어 원격 브랜치 끝에 이어 붙여 푸시한다.
로컬 이력은 건드리지 않고, 원격에는 force 없이 fast-forward로만 올린다.
로컬 브랜치를 `git push`로 직접 올리면 비공개 경로가 다시 올라가므로 이 스크립트로만 올린다.

사용:
  python automate/push_public.py main                       # 시험 실행(푸시 안 함)
  python automate/push_public.py main --push                # 실제 푸시
  python automate/push_public.py feature/x --base-branch main --push   # 원격에 없는 새 브랜치
  python automate/push_public.py main --init <옛 원격 SHA>    # 기준점만 기록
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER_PREFIX = "refs/public-sync/"

# 비공개 경로. .gitignore의 비공개 구간과 같은 목록으로 유지한다.
PRIVATE_PATHS = [
    "Tools/blender_pipeline",
    "Tools/unreal_pipeline",
    "automate/unreal",
    "samples/model_pipeline",
    "samples/unreal_pipeline",
    "tests/blender",
    "tests/automated/test_model_*.py",
    "tests/automated/test_unreal_*.py",
    "tests/frame_interpolation_unreal_test.py",
    "docs/ai-asset-pipeline",
    "docs/blender_pipeline.md",
    "docs/tool-usage/unreal_*.md",
    "docs/ai-dev-log/*blender*",
    "docs/ai-dev-log/*unreal*",
]


def git(repo: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    if check and result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise SystemExit(f"git {' '.join(args[:3])} 실패:\n{detail}")
    return result.stdout.strip()


def rev_parse(repo: Path, ref: str) -> str | None:
    value = git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False)
    return value or None


def remove_readonly(function, path, _excinfo) -> None:
    os.chmod(path, stat.S_IWRITE)
    function(path)


def resolve_synced_point(args: argparse.Namespace, local_tip: str) -> tuple[str, str]:
    """(로컬 기준 커밋, 원격에서 시작할 브랜치 이름)을 정한다."""
    marker = rev_parse(ROOT, MARKER_PREFIX + args.branch)
    if marker:
        return marker, args.remote_branch
    if args.base_branch:
        base_marker = rev_parse(ROOT, MARKER_PREFIX + args.base_branch)
        if not base_marker:
            raise SystemExit(f"기준 브랜치 {args.base_branch}의 기준점이 없다. --init으로 먼저 기록한다.")
        merge_base = git(ROOT, "merge-base", base_marker, local_tip)
        return merge_base, args.base_remote_branch or args.base_branch
    raise SystemExit(
        f"{args.branch}의 공개 기준점이 없다. 이미 원격에 있으면 --init <옛 원격 SHA>로 기록하고, "
        "새 브랜치면 --base-branch <기준 브랜치>를 지정한다."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("branch", help="올릴 로컬 브랜치")
    parser.add_argument("--remote-branch", help="원격 브랜치 이름(기본: 로컬과 같음)")
    parser.add_argument("--base-branch", help="공개 기준점이 없는 새 브랜치의 기준 로컬 브랜치")
    parser.add_argument("--base-remote-branch", help="기준 브랜치에 대응하는 원격 브랜치(기본: 같은 이름)")
    parser.add_argument("--init", metavar="SHA", help="이 브랜치의 공개 기준점(옛 원격에 대응하는 로컬 커밋)만 기록")
    parser.add_argument("--push", action="store_true", help="실제로 푸시한다(없으면 시험 실행)")
    args = parser.parse_args()
    args.remote_branch = args.remote_branch or args.branch

    local_tip = rev_parse(ROOT, args.branch)
    if not local_tip:
        raise SystemExit(f"로컬 브랜치 {args.branch}를 찾을 수 없다.")

    if args.init:
        sha = rev_parse(ROOT, args.init)
        if not sha:
            raise SystemExit(f"커밋 {args.init}을 찾을 수 없다.")
        git(ROOT, "update-ref", MARKER_PREFIX + args.branch, sha)
        print(f"기준점 기록: {MARKER_PREFIX}{args.branch} = {sha[:8]}")
        return

    synced, start_branch = resolve_synced_point(args, local_tip)
    is_ancestor = subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", synced, local_tip])
    if is_ancestor.returncode:
        raise SystemExit(f"기준점 {synced[:8]}이 {args.branch}의 조상이 아니다. 이력이 바뀌었는지 확인한다.")

    merges = git(ROOT, "rev-list", "--merges", f"{synced}..{local_tip}").split()
    if merges:
        print(f"주의: 범위에 병합 커밋 {len(merges)}개가 있다. 병합 자체는 올라가지 않고 선형으로 이어 붙인다.")

    remote_url = git(ROOT, "remote", "get-url", "origin")
    work = Path(tempfile.mkdtemp(prefix="push_public_"))
    try:
        patch_dir = work / "patches"
        clone_dir = work / "clone"
        excludes = [f":(exclude){path}" for path in PRIVATE_PATHS]
        git(ROOT, "format-patch", "-q", "--binary", "-o", str(patch_dir), f"{synced}..{local_tip}", "--", ".", *excludes)
        patches = sorted(patch_dir.glob("*.patch")) if patch_dir.is_dir() else []
        print(f"기준 {synced[:8]} 이후 공개 변경이 있는 커밋: {len(patches)}개")

        git(work, "clone", "-q", "--single-branch", "--branch", start_branch, remote_url, str(clone_dir))
        base_tip = git(clone_dir, "rev-parse", "HEAD")
        if patches:
            result = subprocess.run(
                ["git", "-C", str(clone_dir), "am", "--3way", "--committer-date-is-author-date",
                 *[str(patch) for patch in patches]],
                text=True, encoding="utf-8", errors="replace", capture_output=True,
            )
            if result.returncode:
                failed = git(clone_dir, "am", "--show-current-patch=diff", check=False).splitlines()[:1]
                git(clone_dir, "am", "--abort", check=False)
                print((result.stdout + result.stderr).strip(), file=sys.stderr)
                raise SystemExit("패치 적용 충돌. 충돌 커밋을 수동으로 정리하거나 해당 커밋을 쪼갠 뒤 다시 실행한다. "
                                 f"{failed}")
            print(git(clone_dir, "log", "--oneline", f"{base_tip}..HEAD"))

        if not args.push:
            print("시험 실행이라 푸시하지 않았다. 실제로 올리려면 --push를 붙인다.")
            return
        if patches:
            git(clone_dir, "push", remote_url, f"HEAD:refs/heads/{args.remote_branch}")
        git(ROOT, "update-ref", MARKER_PREFIX + args.branch, local_tip)
        print(f"푸시 완료: {args.remote_branch}, 기준점 = {local_tip[:8]}")
    finally:
        shutil.rmtree(work, onerror=remove_readonly)


if __name__ == "__main__":
    main()
