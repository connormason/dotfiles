"""
Unit tests for stow/ghtools/.local/bin/git-prune-merged
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType

    GitRunner = Callable[..., str]

REPO_ROOT   = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / 'stow' / 'ghtools' / '.local' / 'bin' / 'git-prune-merged'


def _load_module() -> ModuleType:
    """
    Import the extension-less ``git-prune-merged`` script as module ``git_prune_merged``
    """
    loader = importlib.machinery.SourceFileLoader('git_prune_merged', str(SCRIPT_PATH))
    spec   = importlib.util.spec_from_loader('git_prune_merged', loader)
    assert spec is not None

    module = importlib.util.module_from_spec(spec)
    sys.modules['git_prune_merged'] = module

    # The script lives in a stow package: keep exec_module from leaving a __pycache__ that stow would link into $HOME
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


module = _load_module()

BranchAction           = module.BranchAction
LocalBranch            = module.LocalBranch
MergedPR               = module.MergedPR
PruneError             = module.PruneError
classify_by_git        = module.classify_by_git
classify_with_prs      = module.classify_with_prs
default_branch         = module.default_branch
delete_branch          = module.delete_branch
fetch_merged_prs       = module.fetch_merged_prs
find_prunable_branches = module.find_prunable_branches
list_local_branches    = module.list_local_branches
protected_reason       = module.protected_reason
require_repository     = module.require_repository


# ==================================================================================================
# Helpers
# ==================================================================================================


def _commit(git: GitRunner, message: str) -> str:
    """
    Add an empty commit to the checked-out branch and return its sha
    """
    git('commit', '--quiet', '--allow-empty', '-m', message)
    return git('rev-parse', 'HEAD')


def _verdict(name: str, action: Any, reason: str = 'because') -> Any:
    """
    Build a verdict for a branch with a fixed tip
    """
    return module.BranchVerdict(_branch(name, '1' * 40), action, reason)


def _plain(text: str) -> str:
    """
    Strip ANSI escape sequences from captured output
    """
    return re.sub(r'\x1b\[[0-9;]*m', '', text)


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
    monkeypatch.setattr(module, 'run', fake_capture)
    return run


@pytest.fixture
def prune(monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[int, list[str]]]:
    """
    Run ``main`` against canned verdicts, returning its exit code and the names of the branches it deleted

    Keyword arguments: ``verdicts`` (the classification result), ``confirmed`` (the prompt answer), ``failing``
    (branch names whose deletion fails), ``fallback`` (whether the git-history fallback was used).
    """
    def run_main(
        *argv: str,
        verdicts: list[Any],
        confirmed: bool = True,
        failing: tuple[str, ...] = (),
        fallback: bool = False,
    ) -> tuple[int, list[str]]:
        deleted: list[str] = []

        def fake_delete(branch: Any) -> str | None:
            if branch.name in failing:
                return 'boom'
            deleted.append(branch.name)
            return None

        monkeypatch.setattr(module, 'require_repository',     lambda: None)
        monkeypatch.setattr(module, 'find_prunable_branches', lambda: (verdicts, fallback))
        monkeypatch.setattr(module, 'delete_branch',          fake_delete)
        monkeypatch.setattr(module, 'confirm',                lambda *_a, **_k: confirmed)

        return module.main(list(argv)), deleted

    return run_main


# ==================================================================================================
# Mock constructors
# ==================================================================================================


def _branch(name: str, tip: str, worktree: Path | None = None) -> Any:
    """
    Build a LocalBranch value
    """
    return LocalBranch(name=name, tip=tip, worktree=worktree)


def _pr(number: int, head_oid: str, base: str = 'main', merged_at: str = '2026-01-01T00:00:00Z') -> Any:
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

        monkeypatch.setattr(module, 'run', fake_capture)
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

        monkeypatch.setattr(module, 'run', missing)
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
        prs: dict[str, list[Any] | None],
        *,
        installed: bool = True,
    ) -> None:
        """
        Patch the gh lookup to answer from ``prs`` (branches absent from the mapping have no merged PRs)
        """
        monkeypatch.setattr(module, 'fetch_merged_prs', lambda name: prs.get(name, []))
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


class TestRequireRepository:
    """
    Tests for require_repository
    """
    @pytest.mark.usefixtures('git')
    def test_inside_a_repository_passes(self) -> None:
        """
        Test that a work tree raises nothing
        """
        require_repository()

    def test_outside_a_repository_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a failing rev-parse is reported as not being inside a repository
        """
        monkeypatch.setattr(module, 'run', lambda cmd: subprocess.CompletedProcess(cmd, 128, stdout='', stderr='fatal'))
        with pytest.raises(PruneError, match='not inside a git repository'):
            require_repository()

    def test_missing_git_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a missing git executable is reported rather than raised as OSError
        """
        def missing(cmd: list[str]) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError(cmd[0])

        monkeypatch.setattr(module, 'run', missing)
        with pytest.raises(PruneError, match='git is not installed'):
            require_repository()


# ==================================================================================================
# Unit tests: command line
# ==================================================================================================


class TestArguments:
    """
    Tests for option parsing
    """
    def test_defaults_are_a_dry_run(self) -> None:
        """
        Test that no option means list-only without remote pruning
        """
        args = module.build_parser().parse_args([], namespace=module.Args())
        assert (args.delete, args.yes, args.prune_remote) == (False, False, False)

    @pytest.mark.parametrize(
        ('argv', 'attr'),
        [
            (['-d'],             'delete'),
            (['--delete'],       'delete'),
            (['-y'],             'yes'),
            (['--yes'],          'yes'),
            (['-p'],             'prune_remote'),
            (['--prune-remote'], 'prune_remote'),
        ],
    )
    def test_flags_set_their_attribute(self, argv: list[str], attr: str) -> None:
        """
        Test that each short and long flag sets the matching attribute
        """
        args = module.build_parser().parse_args(argv, namespace=module.Args())
        assert getattr(args, attr) is True


class TestMain:
    """
    Tests for the main run flow
    """
    VERDICTS: tuple[Any, ...] = (
        _verdict('merged-a', BranchAction.DELETE),
        _verdict('merged-b', BranchAction.DELETE),
        _verdict('wip',      BranchAction.KEEP),
        _verdict('main',     BranchAction.SKIP),
    )

    def test_dry_run_lists_without_deleting(
        self,
        prune: Callable[..., tuple[int, list[str]]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the default run reports every group, deletes nothing, and points at --delete
        """
        code, deleted = prune(verdicts=list(self.VERDICTS))
        out           = _plain(capsys.readouterr().out)

        assert (code, deleted) == (0, [])
        for name in ('merged-a', 'merged-b', 'wip', 'main'):
            assert name in out
        assert 'Run with --delete' in out

    def test_delete_with_yes_removes_the_merged_branches(
        self,
        prune: Callable[..., tuple[int, list[str]]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that --delete --yes deletes only the DELETE verdicts and prints the sha for restoring them
        """
        code, deleted = prune('--delete', '--yes', verdicts=list(self.VERDICTS))

        assert (code, deleted) == (0, ['merged-a', 'merged-b'])
        assert 'was 1111111' in _plain(capsys.readouterr().out)

    def test_declined_confirmation_deletes_nothing(self, prune: Callable[..., tuple[int, list[str]]]) -> None:
        """
        Test that answering no to the prompt cancels with the user-cancelled exit code
        """
        assert prune('--delete', verdicts=list(self.VERDICTS), confirmed=False) == (3, [])

    def test_failed_deletion_exits_nonzero_after_trying_the_rest(
        self,
        prune: Callable[..., tuple[int, list[str]]],
    ) -> None:
        """
        Test that one failing deletion does not stop the others but fails the run
        """
        code, deleted = prune('--delete', '--yes', verdicts=list(self.VERDICTS), failing=('merged-a',))

        assert code == 1
        assert deleted == ['merged-b']

    def test_nothing_to_delete(
        self,
        prune: Callable[..., tuple[int, list[str]]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that a run with no merged branches says so, even with --delete
        """
        code, deleted = prune('--delete', '--yes', verdicts=[_verdict('wip', BranchAction.KEEP)])

        assert (code, deleted) == (0, [])
        assert 'No merged branches to delete' in _plain(capsys.readouterr().out)

    def test_fallback_warning(
        self,
        prune: Callable[..., tuple[int, list[str]]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the git-history fallback is announced
        """
        prune(verdicts=list(self.VERDICTS), fallback=True)
        assert 'GitHub is unreachable' in _plain(capsys.readouterr().out)

    @pytest.mark.parametrize(('returncode', 'expected_code'), [(0, 0), (1, 2)])
    def test_prune_remote_fetches_first(
        self,
        prune: Callable[..., tuple[int, list[str]]],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        returncode: int,
        expected_code: int,
    ) -> None:
        """
        Test that --prune-remote runs git fetch --prune first and a failed fetch stops the run
        """
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, returncode, stdout='', stderr='')

        monkeypatch.setattr(subprocess, 'run', fake_run)
        code, _deleted = prune('--prune-remote', verdicts=list(self.VERDICTS))

        assert calls == [['git', 'fetch', '--prune']]
        assert code == expected_code
        if returncode:
            assert 'git fetch --prune failed' in _plain(capsys.readouterr().err)

    def test_outside_a_repository_exits_with_setup_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that running outside a repository prints an error and exits 2 without touching anything
        """
        monkeypatch.setattr(module, 'run', lambda cmd: subprocess.CompletedProcess(cmd, 128, stdout='', stderr='fatal'))

        assert module.main([]) == 2
        assert 'not inside a git repository' in _plain(capsys.readouterr().err)
