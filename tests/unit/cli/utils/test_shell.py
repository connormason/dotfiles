"""
Unit tests for shell_command's execution modes (inherited, captured, tee)
"""
from __future__ import annotations

import inspect
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from cli.utils import shell
from cli.utils.shell import ShellCommandError
from cli.utils.shell import pty_window_size
from cli.utils.shell import shell_command

# Generous upper bound: the child sleeps 30s, so anything near this means the timeout never fired
PROMPT_SECONDS = 5


class TestShellCommandSignature:
    """
    Tests for the parameters shell_command accepts
    """
    def test_indent_parameter_is_gone(self) -> None:
        """
        Test that child output can no longer be re-indented
        """
        assert 'indent' not in inspect.signature(shell_command).parameters

    def test_tee_and_capture_output_are_mutually_exclusive(self) -> None:
        """
        Test that asking for both modes at once is rejected before anything runs
        """
        with pytest.raises(ValueError, match='mutually exclusive'):
            shell_command(['true'], tee=True, capture_output=True)


class TestShellCommandInherited:
    """
    Tests for shell_command's default mode, where the child inherits this process's stdio
    """
    def test_child_writes_straight_to_the_file_descriptor(self, capfd: pytest.CaptureFixture[str]) -> None:
        """
        Test that the child's output reaches stdout unmodified and is not captured on the result
        """
        result = shell_command(['sh', '-c', 'printf "a\\rb\\n"'])

        assert capfd.readouterr().out == 'a\rb\n'
        assert result.stdout is None

    def test_buffered_output_is_flushed_before_the_child_starts(self, capfd: pytest.CaptureFixture[str]) -> None:
        """
        Test that text printed before the call precedes the child's output even when stdout is a pipe
        """
        sys.stdout.write('before\n')
        shell_command(['sh', '-c', 'echo child'])

        assert capfd.readouterr().out == 'before\nchild\n'

    def test_nonzero_exit_raises_when_check_true(self) -> None:
        """
        Test that a failing child raises ShellCommandError with its exit code
        """
        with pytest.raises(ShellCommandError) as exc_info:
            shell_command(['sh', '-c', 'exit 3'])
        assert exc_info.value.returncode == 3

    def test_nonzero_exit_is_returned_when_check_false(self) -> None:
        """
        Test that check=False hands the exit code back instead of raising
        """
        assert shell_command(['sh', '-c', 'exit 3'], check=False).returncode == 3

    def test_timeout_returns_sentinel_when_check_false(self) -> None:
        """
        Test that a timed-out child returns returncode -1 promptly when check is disabled
        """
        start  = time.monotonic()
        result = shell_command(['sleep', '30'], timeout=0.3, check=False)
        assert result.returncode == -1
        assert time.monotonic() - start < PROMPT_SECONDS

    def test_timeout_raises_when_check_true(self) -> None:
        """
        Test that a timed-out child raises TimeoutExpired promptly when check is enabled
        """
        start = time.monotonic()
        with pytest.raises(subprocess.TimeoutExpired):
            shell_command(['sleep', '30'], timeout=0.3)
        assert time.monotonic() - start < PROMPT_SECONDS


class TestShellCommandCapture:
    """
    Tests for shell_command with capture_output=True
    """
    def test_stdout_and_stderr_are_captured(self, capfd: pytest.CaptureFixture[str]) -> None:
        """
        Test that nothing reaches the terminal and both streams land on the result
        """
        result = shell_command(['sh', '-c', 'echo out; echo err >&2'], capture_output=True)

        assert result.stdout == 'out\n'
        assert result.stderr == 'err\n'
        assert capfd.readouterr().out == ''

    def test_failure_carries_the_captured_output(self) -> None:
        """
        Test that a failing captured command raises with its output attached
        """
        with pytest.raises(ShellCommandError) as exc_info:
            shell_command(['sh', '-c', 'echo out; echo err >&2; exit 2'], capture_output=True)
        assert exc_info.value.stdout == 'out\n'
        assert exc_info.value.stderr == 'err\n'


class TestShellCommandTee:
    """
    Tests for shell_command(tee=True), which runs the child in a pty, passes its output through and returns it
    """
    def test_output_passes_through_raw_and_is_returned(self, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that carriage returns and ANSI sequences reach stdout untouched and are also returned
        """
        result = shell_command(['sh', '-c', 'printf "a\\rb\\033[2K\\nc\\n"'], tee=True)

        assert capsys.readouterr().out == 'a\rb\033[2K\nc\n'
        assert result.stdout == 'a\rb\033[2K\nc\n'
        assert result.returncode == 0

    def test_newlines_stay_lf_only(self, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that the pty does not turn newlines into CRLF, which would litter piped logs with carriage returns
        """
        shell_command(['sh', '-c', 'echo one; echo two'], tee=True)

        assert capsys.readouterr().out == 'one\ntwo\n'

    def test_child_sees_a_terminal(self) -> None:
        """
        Test that the child's stdout is a tty, which keeps progress bars and color enabled
        """
        result = shell_command(['sh', '-c', 'test -t 1 && echo tty'], tee=True)
        assert result.stdout == 'tty\n'

    def test_buffered_output_is_flushed_before_the_child_starts(self, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that text printed before the call precedes the child's output
        """
        sys.stdout.write('before\n')
        shell_command(['sh', '-c', 'echo child'], tee=True)

        assert capsys.readouterr().out == 'before\nchild\n'

    def test_multibyte_character_split_across_read_chunks(self, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that a character straddling the 1024-byte read boundary is decoded rather than replaced
        """
        code = 'import sys; sys.stdout.write("a" * 1023 + "—\\n")'
        result = shell_command([sys.executable, '-c', code], tee=True)

        assert result.stdout == f'{"a" * 1023}—\n'
        assert capsys.readouterr().out == f'{"a" * 1023}—\n'

    def test_window_size_is_forwarded_to_the_child(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that the child sees the terminal's rows and columns in that order
        """
        monkeypatch.setenv('COLUMNS', '117')
        monkeypatch.setenv('LINES', '31')

        result = shell_command(['stty', 'size'], tee=True)

        assert result.stdout.split() == ['31', '117']

    def test_nonzero_exit_raises_when_check_true(self) -> None:
        """
        Test that a failing child raises ShellCommandError carrying its output
        """
        with pytest.raises(ShellCommandError) as exc_info:
            shell_command(['sh', '-c', 'echo boom; exit 2'], tee=True)
        assert exc_info.value.returncode == 2
        assert 'boom' in exc_info.value.stderr

    def test_nonzero_exit_is_returned_when_check_false(self) -> None:
        """
        Test that check=False hands back the exit code together with the output
        """
        result = shell_command(['sh', '-c', 'echo hello; exit 3'], tee=True, check=False)
        assert result.returncode == 3
        assert 'hello' in result.stdout

    def test_timeout_raises_promptly_when_check_true(self) -> None:
        """
        Test that a silent hung command is killed at the timeout and raises TimeoutExpired
        """
        start = time.monotonic()
        with pytest.raises(subprocess.TimeoutExpired):
            shell_command(['sleep', '30'], tee=True, timeout=0.3, check=True)
        assert time.monotonic() - start < PROMPT_SECONDS

    def test_timeout_returns_sentinel_when_check_false(self) -> None:
        """
        Test that a timed-out command returns returncode -1 promptly when check is disabled
        """
        start  = time.monotonic()
        result = shell_command(['sleep', '30'], tee=True, timeout=0.3, check=False)
        assert result.returncode == -1
        assert time.monotonic() - start < PROMPT_SECONDS

    def test_timeout_keeps_output_emitted_before_the_kill(self) -> None:
        """
        Test that output produced before the timeout is preserved on the returned result
        """
        result = shell_command(['sh', '-c', 'echo before; sleep 30'], tee=True, timeout=1, check=False)
        assert result.returncode == -1
        assert 'before' in result.stdout

    def test_normal_completion_with_timeout_set(self) -> None:
        """
        Test that a command finishing inside the timeout returns its output and exit code
        """
        result = shell_command(['sh', '-c', 'echo hello; exit 3'], tee=True, timeout=10, check=False)
        assert result.returncode == 3
        assert 'hello' in result.stdout

    def test_read_loop_exception_propagates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that an exception raised inside the read loop reaches the caller unchanged
        """
        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError('poll failed')

        monkeypatch.setattr(shell.select, 'select', boom)
        with pytest.raises(RuntimeError, match='poll failed'):
            shell_command(['sleep', '30'], tee=True, timeout=0.3, check=False)

    def test_pty_descriptors_are_closed_when_the_spawn_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that neither end of the pty leaks when the command cannot be started
        """
        opened: list[int] = []
        real_openpty = shell.pty.openpty

        def recording_openpty() -> tuple[int, int]:
            fds = real_openpty()
            opened.extend(fds)
            return fds

        monkeypatch.setattr(shell.pty, 'openpty', recording_openpty)

        with pytest.raises(FileNotFoundError):
            shell_command(['definitely-not-a-real-command-xyz'], tee=True)

        assert len(opened) == 2
        for fd in opened:
            with pytest.raises(OSError):
                os.fstat(fd)


class TestPtyWindowSize:
    """
    Tests for pty_window_size
    """
    def test_packs_rows_before_columns(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that struct winsize receives (rows, cols), the reverse of shutil.get_terminal_size
        """
        monkeypatch.setattr(shell.shutil, 'get_terminal_size', lambda *_a, **_k: os.terminal_size((132, 50)))
        assert struct.unpack('HHHH', pty_window_size()) == (50, 132, 0, 0)
