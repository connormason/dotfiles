"""
Unit tests for the merged-branch pruning helpers
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from cli.utils import branches as branches_module
from cli.utils.branches import BranchAction
from cli.utils.branches import LocalBranch
from cli.utils.branches import MergedPR
from cli.utils.branches import classify_by_git
from cli.utils.branches import classify_with_prs
from cli.utils.branches import default_branch
from cli.utils.branches import delete_branch
from cli.utils.branches import fetch_merged_prs
from cli.utils.branches import find_prunable_branches
from cli.utils.branches import list_local_branches
from cli.utils.branches import protected_reason

if TYPE_CHECKING:
    from collections.abc import Callable

    GitRunner = Callable[..., str]


# ==================================================================================================
# Fixtures
# ==================================================================================================


@pytest.fixture
def git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitRunner:
    """
    Initialize a throwaway repository on ``main`` and route the module's git calls into it

    The returned callable runs git in the repository and returns stripped stdout.
    """
    repo = tmp_path / 'repo'
    repo.mkdir()

    def run(*args: str) -> str:
        result = subprocess.run(
            ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *args],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()

    def fake_capture(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.run(cmd, cwd=repo, capture_output=True, text=True, check=False)

    run('init', '--quiet', '--initial-branch=main')
    run('commit', '--quiet', '--allow-empty', '-m', 'root')
    monkeypatch.setattr(branches_module, 'capture_command', fake_capture)
    return run


# ==================================================================================================
# Helpers + mock constructors
# ==================================================================================================


def _commit(git: GitRunner, message: str) -> str:
    """
    Add an empty commit to the checked-out branch and return its sha
    """
    git('commit', '--quiet', '--allow-empty', '-m', message)
    return git('rev-parse', 'HEAD')


def _branch(name: str, tip: str, worktree: Path | None = None) -> LocalBranch:
    """
    Build a LocalBranch value
    """
    return LocalBranch(name=name, tip=tip, worktree=worktree)


def _pr(number: int, head_oid: str, base: str = 'main', merged_at: str = '2026-01-01T00:00:00Z') -> MergedPR:
    """
    Build a MergedPR value
    """
    return MergedPR(number=number, base=base, head_oid=head_oid, merged_at=merged_at)


# ==================================================================================================
# Unit tests: gh and git queries
# ==================================================================================================


class TestFetchMergedPRs:
    """
    Tests for fetch_merged_prs
    """
    @staticmethod
    def _gh_returning(monkeypatch: pytest.MonkeyPatch, stdout: str, returncode: int = 0) -> list[list[str]]:
        """
        Patch the gh call to return canned output, recording each command line
        """
        calls: list[list[str]] = []

        def fake_capture(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr='')

        monkeypatch.setattr(branches_module, 'capture_command', fake_capture)
        return calls

    def test_parses_sorts_and_drops_fork_prs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that PRs are parsed, ordered newest first, and fork PRs sharing the branch name are ignored
        """
        records: list[dict[str, Any]] = [
            {
                'number':           1,
                'baseRefName':      'main',
                'headRefOid':       'a' * 40,
                'mergedAt':         '2026-01-01T00:00:00Z',
                'isCrossRepository': False,
            },
            {
                'number':           2,
                'baseRefName':      'dev-patch',
                'headRefOid':       'b' * 40,
                'mergedAt':         '2026-02-01T00:00:00Z',
                'isCrossRepository': False,
            },
            {
                'number':           3,
                'baseRefName':      'main',
                'headRefOid':       'c' * 40,
                'mergedAt':         '2026-03-01T00:00:00Z',
                'isCrossRepository': True,
            },
        ]
        calls = self._gh_returning(monkeypatch, json.dumps(records))

        prs = fetch_merged_prs('feature')
        assert prs is not None
        assert [pr.number for pr in prs] == [2, 1]

        assert prs[0].base == 'dev-patch'
        assert calls[0][:3] == ['gh', 'pr', 'list']
        assert calls[0][calls[0].index('--head') + 1] == 'feature'

    def test_empty_result_is_an_empty_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a branch without merged PRs yields an empty list, not None
        """
        self._gh_returning(monkeypatch, '[]')
        assert fetch_merged_prs('feature') == []

    @pytest.mark.parametrize(
        ('stdout', 'returncode'),
        [
            ('',          1),
            ('not json',  0),
        ],
    )
    def test_failure_returns_none(self, monkeypatch: pytest.MonkeyPatch, stdout: str, returncode: int) -> None:
        """
        Test that a failing gh call or unparsable output yields None
        """
        self._gh_returning(monkeypatch, stdout, returncode)
        assert fetch_merged_prs('feature') is None

    def test_missing_gh_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a missing gh executable yields None
        """
        def missing(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError(cmd[0])

        monkeypatch.setattr(branches_module, 'capture_command', missing)
        assert fetch_merged_prs('feature') is None


class TestListLocalBranches:
    """
    Tests for list_local_branches and default_branch
    """
    def test_lists_branches_with_tips_and_worktrees(self, git: GitRunner, tmp_path: Path) -> None:
        """
        Test that branches are sorted by name with their tips, and checked-out ones carry their worktree path
        """
        git('branch', 'zeta')
        git('branch', 'alpha')
        worktree = tmp_path / 'wt'
        git('worktree', 'add', '--quiet', str(worktree), 'alpha')

        found = {branch.name: branch for branch in list_local_branches()}

        assert list(found) == ['alpha', 'main', 'zeta']
        assert found['main'].tip == git('rev-parse', 'main')
        assert found['main'].worktree is not None
        assert found['main'].worktree.resolve() == Path(git('rev-parse', '--show-toplevel')).resolve()
        assert found['alpha'].worktree is not None
        assert found['alpha'].worktree.resolve() == worktree.resolve()
        assert found['zeta'].worktree is None

    @pytest.mark.usefixtures('git')
    def test_default_branch_falls_back_to_main(self) -> None:
        """
        Test that default_branch returns main when origin/HEAD is not set
        """
        assert default_branch() == 'main'

    def test_default_branch_reads_origin_head(self, git: GitRunner) -> None:
        """
        Test that default_branch resolves origin/HEAD to the remote-tracking ref
        """
        git('update-ref', 'refs/remotes/origin/trunk', 'HEAD')
        git('symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/trunk')
        assert default_branch() == 'origin/trunk'


# ==================================================================================================
# Unit tests: classification
# ==================================================================================================


class TestProtectedReason:
    """
    Tests for protected_reason
    """
    @pytest.mark.parametrize(
        ('name', 'default', 'protected'),
        [
            ('main',              'origin/main',  True),
            ('trunk',             'origin/trunk', True),
            ('master',            'origin/main',  True),
            ('dev-patch',         'origin/main',  True),
            ('dev-minor',         'origin/main',  True),
            ('release/1.2',       'origin/main',  True),
            ('backup/old-branch', 'origin/main',  True),
            ('feature',           'origin/main',  False),
            ('worktree-foo',      'origin/main',  False),
            ('develop-ment',      'origin/main',  False),
        ],
    )
    def test_protected_names(self, name: str, default: str, protected: bool) -> None:
        """
        Test that the default branch and long-lived names are protected while feature branches are not
        """
        assert (protected_reason(_branch(name, 'a' * 40), default) is not None) is protected

    def test_checked_out_branch_is_protected(self) -> None:
        """
        Test that a branch checked out in a worktree is protected and the reason names the path
        """
        reason = protected_reason(_branch('feature', 'a' * 40, Path('/work/tree')), 'origin/main')
        assert reason is not None
        assert '/work/tree' in reason


class TestClassifyWithPRs:
    """
    Tests for classify_with_prs
    """
    def test_tip_equal_to_merged_head_is_deleted(self, git: GitRunner) -> None:
        """
        Test that a branch whose tip is the merged PR head is deleted and the verdict names the PR and target
        """
        git('checkout', '--quiet', '-b', 'feature')
        tip = _commit(git, 'work')

        verdict = classify_with_prs(_branch('feature', tip), [_pr(7, tip, base='dev-patch')])

        assert verdict.action is BranchAction.DELETE
        assert verdict.reason == 'PR #7 merged into dev-patch'

    def test_tip_behind_merged_head_is_deleted(self, git: GitRunner) -> None:
        """
        Test that a branch missing commits that were added to the PR later is still deleted
        """
        git('checkout', '--quiet', '-b', 'feature')
        behind = _commit(git, 'first')
        merged = _commit(git, 'second')

        assert classify_with_prs(_branch('feature', behind), [_pr(7, merged)]).action is BranchAction.DELETE

    def test_commits_after_merge_are_kept(self, git: GitRunner) -> None:
        """
        Test that local commits beyond the merged PR head keep the branch and are counted in the reason
        """
        git('checkout', '--quiet', '-b', 'feature')
        merged = _commit(git, 'merged')
        _commit(git, 'extra one')
        tip = _commit(git, 'extra two')

        verdict = classify_with_prs(_branch('feature', tip), [_pr(7, merged)])

        assert verdict.action is BranchAction.KEEP
        assert '2 local commit(s) not in PR #7' in verdict.reason

    def test_unfetchable_merged_head_is_kept(self, git: GitRunner) -> None:
        """
        Test that a merged head that is absent locally and cannot be fetched keeps the branch
        """
        git('checkout', '--quiet', '-b', 'feature')
        tip = _commit(git, 'work')

        verdict = classify_with_prs(_branch('feature', tip), [_pr(7, 'f' * 40)])

        assert verdict.action is BranchAction.KEEP
        assert 'could not be fetched' in verdict.reason

    def test_missing_merged_head_is_fetched_from_origin(self, git: GitRunner, tmp_path: Path) -> None:
        """
        Test that a merged head absent locally is fetched via refs/pull/N/head and then used to prove the merge
        """
        remote = tmp_path / 'remote.git'
        subprocess.run(['git', 'init', '--quiet', '--bare', '--initial-branch=main', str(remote)], check=True)
        git('remote', 'add', 'origin', str(remote))
        git('push', '--quiet', 'origin', 'main')
        tip = git('rev-parse', 'main')
        git('branch', 'feature', tip)

        # A second clone adds the commit GitHub would expose as the merged PR head, unknown to the primary repository
        clone = tmp_path / 'clone'
        subprocess.run(['git', 'clone', '--quiet', str(remote), str(clone)], check=True, capture_output=True)
        subprocess.run(
            ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '--quiet', '--allow-empty',
             '-m', 'added during review'],
            cwd=clone,
            check=True,
            capture_output=True,
        )

        merged_head = subprocess.run(
            ['git', 'rev-parse', 'HEAD'],
            cwd=clone,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        subprocess.run(
            ['git', 'push', '--quiet', 'origin', 'HEAD:refs/pull/7/head'],
            cwd=clone,
            check=True,
            capture_output=True,
        )

        absent = subprocess.run(['git', 'cat-file', '-e', merged_head], cwd=tmp_path / 'repo', check=False)
        assert absent.returncode != 0

        verdict = classify_with_prs(_branch('feature', tip), [_pr(7, merged_head)])

        assert verdict.action is BranchAction.DELETE
        assert git('cat-file', '-t', merged_head) == 'commit'

    @pytest.mark.usefixtures('git')
    def test_no_prs_is_kept(self) -> None:
        """
        Test that a branch with no merged pull request is kept
        """
        assert classify_with_prs(_branch('feature', 'a' * 40), []).reason == 'no merged pull request'

    @pytest.mark.usefixtures('git')
    def test_failed_query_is_kept(self) -> None:
        """
        Test that a failed GitHub query keeps the branch
        """
        verdict = classify_with_prs(_branch('feature', 'a' * 40), None)
        assert verdict.action is BranchAction.KEEP
        assert 'could not query' in verdict.reason

    def test_older_pr_can_prove_the_merge(self, git: GitRunner) -> None:
        """
        Test that any merged PR containing the tip is enough, even when a newer PR reused the branch name
        """
        git('checkout', '--quiet', '-b', 'feature')
        tip = _commit(git, 'old work')
        git('checkout', '--quiet', 'main')
        git('checkout', '--quiet', '-b', 'other')
        newer = _commit(git, 'unrelated')

        prs = [_pr(9, newer, merged_at='2026-03-01T00:00:00Z'), _pr(3, tip, merged_at='2026-01-01T00:00:00Z')]
        verdict = classify_with_prs(_branch('feature', tip), prs)

        assert verdict.action is BranchAction.DELETE
        assert verdict.pr is not None
        assert verdict.pr.number == 3


class TestClassifyByGit:
    """
    Tests for classify_by_git
    """
    def test_merged_branch_is_deleted(self, git: GitRunner) -> None:
        """
        Test that a branch reachable from the target is deleted
        """
        git('checkout', '--quiet', '-b', 'feature')
        tip = _commit(git, 'work')
        git('checkout', '--quiet', 'main')
        git('merge', '--quiet', '--no-ff', 'feature', '-m', 'merge')

        verdict = classify_by_git(_branch('feature', tip), 'main')

        assert verdict.action is BranchAction.DELETE
        assert 'merged into main' in verdict.reason

    def test_unmerged_branch_is_kept(self, git: GitRunner) -> None:
        """
        Test that a branch with commits outside the target is kept
        """
        git('checkout', '--quiet', '-b', 'feature')
        tip = _commit(git, 'work')
        git('checkout', '--quiet', 'main')

        assert classify_by_git(_branch('feature', tip), 'main').action is BranchAction.KEEP

    def test_branch_at_target_tip_is_kept(self, git: GitRunner) -> None:
        """
        Test that a fresh branch with no commits beyond the target is not mistaken for a merged one
        """
        git('branch', 'fresh')
        verdict = classify_by_git(_branch('fresh', git('rev-parse', 'fresh')), 'main')

        assert verdict.action is BranchAction.KEEP
        assert 'no commits beyond main' in verdict.reason

    @pytest.mark.usefixtures('git')
    def test_missing_target_is_kept(self) -> None:
        """
        Test that an unresolvable target keeps the branch
        """
        verdict = classify_by_git(_branch('feature', 'a' * 40), 'origin/nowhere')

        assert verdict.action is BranchAction.KEEP
        assert 'not found' in verdict.reason


# ==================================================================================================
# Unit tests: whole-repository classification and deletion
# ==================================================================================================


class TestFindPrunableBranches:
    """
    Tests for find_prunable_branches
    """
    @staticmethod
    def _stub_gh(
        monkeypatch: pytest.MonkeyPatch,
        prs: dict[str, list[MergedPR] | None],
        *,
        installed: bool = True,
    ) -> None:
        """
        Patch the gh lookup to answer from ``prs`` (branches absent from the mapping have no merged PRs)
        """
        monkeypatch.setattr(branches_module, 'fetch_merged_prs', lambda name: prs.get(name, []))
        monkeypatch.setattr(shutil,          'which',            lambda _name: '/usr/bin/gh' if installed else None)

    def test_classifies_every_branch(self, git: GitRunner, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that merged, unmerged, and protected branches each get the matching verdict
        """
        git('checkout', '--quiet', '-b', 'merged')
        merged_tip = _commit(git, 'merged work')
        git('checkout', '--quiet', 'main')
        git('branch', 'no-pr')
        git('branch', 'backup/keepsake')
        self._stub_gh(monkeypatch, {'merged': [_pr(5, merged_tip)]})

        verdicts, used_fallback = find_prunable_branches()
        actions = {verdict.branch.name: verdict.action for verdict in verdicts}

        assert not used_fallback
        assert actions == {
            'backup/keepsake': BranchAction.SKIP,
            'main':            BranchAction.SKIP,
            'merged':          BranchAction.DELETE,
            'no-pr':           BranchAction.KEEP,
        }

    def test_branch_targeted_by_other_merged_prs_is_skipped(
        self,
        git: GitRunner,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """
        Test that a branch other PRs merged into is protected even though its own PR merged
        """
        git('checkout', '--quiet', '-b', 'staging')
        staging_tip = _commit(git, 'staging work')
        git('checkout', '--quiet', '-b', 'feature')
        feature_tip = _commit(git, 'feature work')
        git('checkout', '--quiet', 'main')

        self._stub_gh(monkeypatch, {
            'staging': [_pr(1, staging_tip)],
            'feature': [_pr(2, feature_tip, base='staging')],
        })

        verdicts, _used_fallback = find_prunable_branches()
        by_name = {verdict.branch.name: verdict for verdict in verdicts}

        assert by_name['feature'].action is BranchAction.DELETE
        assert by_name['staging'].action is BranchAction.SKIP
        assert 'target' in by_name['staging'].reason

    @pytest.mark.parametrize('installed', [True, False])
    def test_falls_back_to_git_history(
        self,
        git: GitRunner,
        monkeypatch: pytest.MonkeyPatch,
        installed: bool,
    ) -> None:
        """
        Test that git history decides when gh is missing or every query fails
        """
        git('checkout', '--quiet', '-b', 'merged')
        _commit(git, 'work')
        git('checkout', '--quiet', 'main')
        git('merge', '--quiet', '--no-ff', 'merged', '-m', 'merge')
        git('branch', 'unmerged', 'merged~0')
        git('checkout', '--quiet', '-b', 'ahead')
        _commit(git, 'ahead work')
        git('checkout', '--quiet', 'main')
        self._stub_gh(monkeypatch, {'merged': None, 'unmerged': None, 'ahead': None}, installed=installed)

        verdicts, used_fallback = find_prunable_branches()
        actions = {verdict.branch.name: verdict.action for verdict in verdicts}

        assert used_fallback
        assert actions['merged'] is BranchAction.DELETE
        assert actions['ahead']  is BranchAction.KEEP

    def test_partial_gh_failure_keeps_only_the_failed_branch(
        self,
        git: GitRunner,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """
        Test that one failed query keeps that branch without discarding the other GitHub answers
        """
        git('checkout', '--quiet', '-b', 'good')
        good_tip = _commit(git, 'good work')
        git('checkout', '--quiet', 'main')
        git('branch', 'flaky')
        self._stub_gh(monkeypatch, {'good': [_pr(1, good_tip)], 'flaky': None})

        verdicts, used_fallback = find_prunable_branches()
        actions = {verdict.branch.name: verdict.action for verdict in verdicts}

        assert not used_fallback
        assert actions['good']  is BranchAction.DELETE
        assert actions['flaky'] is BranchAction.KEEP


class TestDeleteBranch:
    """
    Tests for delete_branch
    """
    def test_deletes_the_branch(self, git: GitRunner) -> None:
        """
        Test that an unmerged-by-git branch is force-deleted and success returns None
        """
        git('checkout', '--quiet', '-b', 'feature')
        tip = _commit(git, 'work')
        git('checkout', '--quiet', 'main')

        assert delete_branch(_branch('feature', tip)) is None
        assert git('branch', '--list', 'feature') == ''

    @pytest.mark.usefixtures('git')
    def test_missing_branch_returns_the_error(self) -> None:
        """
        Test that deleting a nonexistent branch returns git's error message
        """
        error = delete_branch(_branch('ghost', 'a' * 40))
        assert error is not None
        assert 'ghost' in error
