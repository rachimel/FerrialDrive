"""공개 저장소 동기화

로컬 브랜치의 새 커밋마다 트리에서 비공개 경로를 뺀 커밋을 다시 만들어 원격 브랜치 끝에 이어 붙여 푸시한다.
작성자·날짜·메시지와 병합 구조를 유지하며, 비공개 경로만 바꾼 커밋은 건너뛴다.
로컬 브랜치와 작업 트리는 건드리지 않고, 원격에는 force 없이 fast-forward로만 올린다.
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

    remote_url = git(ROOT, "remote", "get-url", "origin")
    git(ROOT, "fetch", "-q", "--no-tags", remote_url, f"refs/heads/{start_branch}")
    base_tip = git(ROOT, "rev-parse", "FETCH_HEAD")

    work = Path(tempfile.mkdtemp(prefix="push_public_"))
    try:
        filter_tree = TreeFilter(work / "index")
        # 원격에만 있는 공개 전용 수정(비공개 경로 정리 등). 재구성 내내 유지한다.
        public_only = set(git(ROOT, "diff", "--name-only", filter_tree(synced), base_tip).split("\n")) - {""}
        if public_only:
            print(f"원격 전용 공개 수정 유지: {', '.join(sorted(public_only))}")

        new_tip = rebuild_history(synced, local_tip, base_tip, filter_tree)
        count = git(ROOT, "rev-list", "--count", f"{base_tip}..{new_tip}")
        merges = git(ROOT, "rev-list", "--count", "--merges", f"{base_tip}..{new_tip}")
        print(f"기준 {synced[:8]} 이후 공개 변경이 있는 커밋: {count}개(병합 {merges}개), 새 끝 {new_tip[:8]}")
        differ = set(git(ROOT, "diff", "--name-only", filter_tree(local_tip), new_tip).split("\n")) - {""}
        if differ - public_only:
            raise SystemExit("재구성 결과가 로컬 끝의 공개 트리와 원격 전용 수정 밖에서 다르다. 푸시하지 않는다.\n"
                             + "\n".join(sorted(differ - public_only)))

        if not args.push:
            print("시험 실행이라 푸시하지 않았다. 실제로 올리려면 --push를 붙인다.")
            return
        if new_tip != base_tip:
            git(ROOT, "push", "-q", remote_url, f"{new_tip}:refs/heads/{args.remote_branch}")
        git(ROOT, "update-ref", MARKER_PREFIX + args.branch, local_tip)
        print(f"푸시 완료: {args.remote_branch}, 기준점 = {local_tip[:8]}")
    finally:
        shutil.rmtree(work, onerror=remove_readonly)


class TreeFilter:
    """커밋의 트리에서 비공개 경로를 뺀 트리 ID를 만든다. 임시 인덱스를 쓰고 작업 트리는 건드리지 않는다."""

    def __init__(self, index_path: Path):
        self.env = {**os.environ, "GIT_INDEX_FILE": str(index_path)}
        self.cache: dict[str, str] = {}

    def run(self, *args: str) -> str:
        result = subprocess.run(["git", "-C", str(ROOT), *args], env=self.env, text=True,
                                encoding="utf-8", errors="replace", capture_output=True)
        if result.returncode:
            raise SystemExit(f"git {' '.join(args[:3])} 실패:\n{(result.stderr or result.stdout).strip()}")
        return result.stdout.strip()

    def __call__(self, commit: str) -> str:
        if commit not in self.cache:
            self.run("read-tree", commit)
            self.run("rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", "--", *PRIVATE_PATHS)
            self.cache[commit] = self.run("write-tree")
        return self.cache[commit]


def rebuild_history(synced: str, local_tip: str, base_tip: str, filter_tree: TreeFilter) -> str:
    """synced..local_tip을 공개 트리로 다시 만든다.

    커밋마다 첫 부모 대비 공개 변경을 원격 쪽 대응 커밋 위에 3-way로 얹는다. 병합 커밋도 첫 부모 대비
    결과(해결 내용 포함)를 얹으므로 병합 구조가 유지되고, 원격 전용 공개 수정도 사라지지 않는다.
    """
    fields = ["%H", "%P", "%an", "%ae", "%ad", "%cn", "%ce", "%cd", "%B"]
    log = git(ROOT, "log", "--reverse", "--topo-order", "--date=raw",
              "--format=" + "%x00".join(fields) + "%x01", f"{synced}..{local_tip}")
    mapped = {synced: base_tip}
    for record in filter(None, (r.lstrip("\n") for r in log.split("\x01"))):
        sha, parents, an, ae, ad, cn, ce, cd, message = record.split("\x00")
        # 범위 밖의 부모는 모두 기준점의 조상이므로 기준점의 공개 커밋에 대응시킨다.
        local_parents = parents.split()
        new_parents = list(dict.fromkeys(mapped.get(p, base_tip) for p in local_parents))
        tree = filter_tree(sha)
        first_tree = filter_tree(local_parents[0])
        onto_tree = git(ROOT, "rev-parse", new_parents[0] + "^{tree}")
        if onto_tree != first_tree:
            merged = subprocess.run(
                ["git", "-C", str(ROOT), "merge-tree", "--write-tree", "--merge-base=" + first_tree, onto_tree, tree],
                text=True, encoding="utf-8", errors="replace", capture_output=True,
            )
            if merged.returncode:
                raise SystemExit(f"{sha[:8]}의 공개 변경이 원격 전용 수정과 충돌한다:\n{merged.stdout.strip()}")
            tree = merged.stdout.split("\n", 1)[0].strip()
        if len(new_parents) == 1 and git(ROOT, "rev-parse", new_parents[0] + "^{tree}") == tree:
            mapped[sha] = new_parents[0]  # 비공개 경로만 바꾼 커밋은 건너뛴다.
            continue
        env = {**os.environ, "GIT_AUTHOR_NAME": an, "GIT_AUTHOR_EMAIL": ae, "GIT_AUTHOR_DATE": ad,
               "GIT_COMMITTER_NAME": cn, "GIT_COMMITTER_EMAIL": ce, "GIT_COMMITTER_DATE": cd}
        args = ["git", "-C", str(ROOT), "commit-tree", tree]
        for parent in new_parents:
            args += ["-p", parent]
        result = subprocess.run(args, input=message, env=env, text=True, encoding="utf-8",
                                errors="replace", capture_output=True)
        if result.returncode:
            raise SystemExit(f"{sha[:8]} 재구성 실패:\n{result.stderr.strip()}")
        mapped[sha] = result.stdout.strip()
    return mapped[local_tip]


if __name__ == "__main__":
    main()
