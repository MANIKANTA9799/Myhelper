from dataclasses import dataclass
import os
from pathlib import Path
import signal
import subprocess
import threading
import time


@dataclass(frozen=True)
class ProcessResult:
    exit_code: int | None
    output: str
    truncated: bool
    timed_out: bool


def process_environment(*, git: bool = False) -> dict[str, str]:
    allowed = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME",
               "USERPROFILE", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    if git:
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1",
                   GIT_TERMINAL_PROMPT="0", GIT_PAGER="cat")
    else:
        env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    return env


def _terminate(process: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
            subprocess.run([str(executable), "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if process.poll() is None:
        process.kill()


def run_bounded(argv: list[str], cwd: Path, *, timeout: float, output_limit: int,
                git: bool = False, input_text: str | None = None) -> ProcessResult:
    options = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
               else {"start_new_session": True})
    process = subprocess.Popen(
        argv, cwd=cwd, env=process_environment(git=git), shell=False,
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options,
    )
    output = bytearray()
    overflow = threading.Event()

    def read_output():
        try:
            while True:
                chunk = process.stdout.read1(4096)
                if not chunk:
                    break
                remaining = output_limit - len(output)
                output.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    overflow.set()
        except OSError:
            pass

    def write_input():
        try:
            process.stdin.write(input_text.encode("utf-8"))
            process.stdin.close()
        except (OSError, BrokenPipeError):
            pass

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    writer = None
    if input_text is not None:
        writer = threading.Thread(target=write_input, daemon=True)
        writer.start()
    deadline = time.monotonic() + timeout
    timed_out = False
    try:
        while process.poll() is None:
            if overflow.is_set() or time.monotonic() >= deadline:
                timed_out = not overflow.is_set()
                _terminate(process)
                break
            time.sleep(0.02)
        process.wait(timeout=5)
    except BaseException:
        _terminate(process)
        raise
    reader.join(timeout=1)
    if reader.is_alive():
        _terminate(process)
        reader.join(timeout=1)
    if writer:
        writer.join(timeout=1)
    if process.stdout and not reader.is_alive():
        process.stdout.close()
    return ProcessResult(process.returncode, bytes(output).decode("utf-8", errors="replace"),
                         overflow.is_set(), timed_out)
