"""
Local git branch pruning helpers: find the branches whose pull request has already merged
"""
from __future__ import annotations

import enum
import fnmatch
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Final

from cli.utils.shell import capture_command

if TYPE_CHECKING:
    import subprocess

__all__ = [
    'GH_QUERY_WORKERS',
    'PROTECTED_BRANCH_PATTERNS',
    'BranchAction',
    'BranchVerdict',
    'LocalBranch',
    'MergedPR',
    'classify_by_git',
    'classify_with_prs',
    'default_branch',
    'delete_branch',
    'fetch_merged_prs',
    'find_prunable_branches',
    'list_local_branches',
    'protected_reason',
]


# ==================================================================================================
# Constants and types
# ==================================================================================================

GH_QUERY_WORKERS: Final[int] = 8

# Long-lived branches that are never deleted, whatever their pull request history says
PROTECTED_BRANCH_PATTERNS: Final[tuple[str, ...]] = (
    'main',
    'master',
    'develop',
    'dev',
    'dev-*',
    'release/*',
    'backup/*',
)


class BranchAction(enum.Enum):
    """
    What pruning does with a branch
    """
    DELETE = 'delete'       # its pull request merged and every local commit is part of it
    KEEP   = 'keep'         # not provably merged: no merged pull request, or local work the pull request lacks
    SKIP   = 'skip'         # protected: checked out, or a long-lived branch


@dataclass(frozen=True)
class LocalBranch:
    """
    A local branch and where it is checked out
    """
    name:     str
    tip:      str
    worktree: Path | None = None


@dataclass(frozen=True)
class MergedPR:
    """
    A merged pull request opened from a branch of this repository
    """
    number:    int
    base:      str
    head_oid:  str
    merged_at: str = ''


@dataclass(frozen=True)
class BranchVerdict:
    """
    The pruning decision for one branch and the reason behind it
    """
    branch: LocalBranch
    action: BranchAction
    reason: str
    pr:     MergedPR | None = None


# ==================================================================================================
# Git and gh queries
# ==================================================================================================


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    """
    Run a git command in the repository, capturing its output

    :param args: git subcommand and arguments
    :return: completed process (never raises on a non-zero exit)
    """
    return capture_command(['git', *args])


def list_local_branches() -> list[LocalBranch]:
    """
    List every local branch with its tip commit and the worktree (if any) that has it checked out

    :return: branches sorted by name
    """
    worktrees: dict[str, Path] = {}

    path: Path | None = None
    for line in _git('worktree', 'list', '--porcelain').stdout.splitlines():
        if line.startswith('worktree '):
            path = Path(line.removeprefix('worktree '))
        elif line.startswith('branch refs/heads/') and path is not None:
            worktrees[line.removeprefix('branch refs/heads/')] = path

    branches: list[LocalBranch] = []
    for line in _git('for-each-ref', '--format=%(refname:short)\t%(objectname)', 'refs/heads').stdout.splitlines():
        name, _, tip = line.partition('\t')
        branches.append(LocalBranch(name=name, tip=tip, worktree=worktrees.get(name)))

    return sorted(branches, key=lambda branch: branch.name)


def default_branch() -> str:
    """
    Resolve the repository's default branch from ``origin/HEAD``

    :return: remote-tracking ref such as ``origin/main``, or ``main`` when ``origin/HEAD`` is not set
    """
    result = _git('symbolic-ref', '--short', 'refs/remotes/origin/HEAD')
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else 'main'


def fetch_merged_prs(branch: str) -> list[MergedPR] | None:
    """
    Query GitHub for the merged pull requests opened from ``branch`` (cross-repository forks excluded)

    :param branch: head branch name
    :return: merged pull requests, newest first; None when ``gh`` is missing or the query failed
    """
    try:
        result = capture_command([
            'gh', 'pr', 'list',
            '--state', 'merged',
            '--head',  branch,
            '--limit', '30',
            '--json',  'number,baseRefName,headRefOid,mergedAt,isCrossRepository',
        ])
    except OSError:
        return None
    else:
        if result.returncode != 0:
            return None

    try:
        records = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None

    prs = [
        MergedPR(
            number=record['number'],
            base=record['baseRefName'],
            head_oid=record['headRefOid'],
            merged_at=record.get('mergedAt') or '',
        )
        for record in records
        if not record.get('isCrossRepository')
    ]
    return sorted(prs, key=lambda pr: pr.merged_at, reverse=True)


def _has_commit(oid: str) -> bool:
    """
    Check whether a commit exists in the local object database
    """
    return _git('cat-file', '-e', f'{oid}^{{commit}}').returncode == 0


def _ensure_pr_head(pr: MergedPR) -> bool:
    """
    Make sure a merged pull request's head commit is in the local object database, fetching ``refs/pull/N/head`` from
    ``origin`` if it is missing (this stores objects only; no branch or remote-tracking ref changes)

    :param pr: merged pull request
    :return: whether the head commit is available locally
    """
    if _has_commit(pr.head_oid):
        return True

    _git('fetch', '--quiet', 'origin', f'refs/pull/{pr.number}/head')
    return _has_commit(pr.head_oid)


def _is_ancestor(ancestor: str, descendant: str) -> bool:
    """
    Check whether ``ancestor`` is reachable from ``descendant`` (a commit is its own ancestor)
    """
    return _git('merge-base', '--is-ancestor', ancestor, descendant).returncode == 0


# ==================================================================================================
# Classification
# ==================================================================================================


def protected_reason(branch: LocalBranch, default: str) -> str | None:
    """
    Explain why a branch must never be pruned

    :param branch: branch to check
    :param default: default branch ref as returned by :func:`default_branch`
    :return: the reason, or None when the branch may be considered for pruning
    """
    if branch.worktree is not None:
        return f'checked out at {branch.worktree}'
    if branch.name == default.removeprefix('origin/'):
        return 'default branch'
    if any(fnmatch.fnmatchcase(branch.name, pattern) for pattern in PROTECTED_BRANCH_PATTERNS):
        return 'protected branch name'
    return None


def classify_with_prs(branch: LocalBranch, prs: list[MergedPR] | None) -> BranchVerdict:
    """
    Decide a branch's fate from its merged pull requests: it is deleted only when its tip is the commit that merged,
    or an ancestor of it, so no local work is lost

    :param branch: the branch to classify
    :param prs: merged pull requests opened from the branch (newest first), or None when the query failed
    :return: the verdict
    """
    if prs is None:
        return BranchVerdict(branch, BranchAction.KEEP, 'could not query GitHub for its pull request')
    if not prs:
        return BranchVerdict(branch, BranchAction.KEEP, 'no merged pull request')

    for pr in prs:
        if (branch.tip == pr.head_oid) or (_ensure_pr_head(pr) and _is_ancestor(branch.tip, pr.head_oid)):
            return BranchVerdict(branch, BranchAction.DELETE, f'PR #{pr.number} merged into {pr.base}', pr)

    newest = prs[0]
    if not _has_commit(newest.head_oid):
        return BranchVerdict(
            branch,
            BranchAction.KEEP,
            f'PR #{newest.number} head {newest.head_oid[:7]} could not be fetched from origin',
            newest,
        )

    ahead = _git('rev-list', '--count', f'{newest.head_oid}..{branch.tip}').stdout.strip() or '?'
    return BranchVerdict(
        branch,
        BranchAction.KEEP,
        f'{ahead} local commit(s) not in PR #{newest.number}, which merged into {newest.base}',
        newest,
    )


def classify_by_git(branch: LocalBranch, target: str) -> BranchVerdict:
    """
    Decide a branch's fate from git history alone (the fallback when GitHub is unreachable). Squash-merged branches
    are invisible to this check and stay.

    :param branch: the branch to classify
    :param target: ref the branch is expected to be merged into
    :return: the verdict
    """
    target_tip = _git('rev-parse', '--verify', '--quiet', target).stdout.strip()
    if not target_tip:
        return BranchVerdict(branch, BranchAction.KEEP, f'target {target} not found')
    if branch.tip == target_tip:
        return BranchVerdict(branch, BranchAction.KEEP, f'no commits beyond {target}')
    if _is_ancestor(branch.tip, target_tip):
        return BranchVerdict(branch, BranchAction.DELETE, f'merged into {target} (git history)')
    return BranchVerdict(branch, BranchAction.KEEP, f'not merged into {target} (git history)')


def find_prunable_branches() -> tuple[list[BranchVerdict], bool]:
    """
    Classify every local branch

    Merge status comes from GitHub pull requests; if ``gh`` is missing or every query fails, git history is used
    instead. A branch that is the target of another branch's merged pull request is protected as well.

    :return: a verdict per branch (sorted by name), and whether the git-history fallback was used
    """
    branches = list_local_branches()
    default  = default_branch()

    verdicts:   dict[str, BranchVerdict] = {}
    candidates: list[LocalBranch]        = []
    for branch in branches:
        reason = protected_reason(branch, default)
        if reason:
            verdicts[branch.name] = BranchVerdict(branch, BranchAction.SKIP, reason)
        else:
            candidates.append(branch)

    results: list[list[MergedPR] | None] = []
    if candidates and shutil.which('gh'):
        with ThreadPoolExecutor(max_workers=GH_QUERY_WORKERS) as executor:
            results = list(executor.map(lambda branch: fetch_merged_prs(branch.name), candidates))

    used_fallback = bool(candidates) and all(result is None for result in results)
    for index, branch in enumerate(candidates):
        verdicts[branch.name] = (
            classify_by_git(branch, default)
            if used_fallback else
            classify_with_prs(branch, results[index])
        )

    targets = {verdict.pr.base for verdict in verdicts.values() if verdict.pr is not None}
    for name, verdict in verdicts.items():
        if (verdict.action is BranchAction.DELETE) and (name in targets):
            verdicts[name] = BranchVerdict(verdict.branch, BranchAction.SKIP, 'target of other merged pull requests')

    return [verdicts[branch.name] for branch in branches], used_fallback


# ==================================================================================================
# Deletion
# ==================================================================================================


def delete_branch(branch: LocalBranch) -> str | None:
    """
    Force-delete a local branch (safe: the caller has verified its tip is part of a merged pull request)

    :param branch: branch to delete
    :return: None on success, otherwise git's error message
    """
    result = _git('branch', '-D', branch.name)
    if result.returncode == 0:
        return None
    return (result.stderr or result.stdout).strip() or f'git branch -D exited {result.returncode}'
