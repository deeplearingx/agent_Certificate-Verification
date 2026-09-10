"""Streamlit 主流程 E2E 测试 - 服务生命周期辅助脚本.

负责以正确的 conda 环境（默认 ``D:\\conda_envs\\docverify-gpu``）启动
``streamlit run langchain_app/app.py``，轮询健康检查端点，收集服务日志，
并在测试结束后按进程树安全终止服务。UI 层面的操作（上传 PDF、点击核验
按钮、截图）由 e2e-testing 技能通过浏览器自动化完成，不在本脚本范围内。

用法::

    D:/conda_envs/docverify-gpu/python.exe scripts/e2e_streamlit_server.py start
    D:/conda_envs/docverify-gpu/python.exe scripts/e2e_streamlit_server.py status
    D:/conda_envs/docverify-gpu/python.exe scripts/e2e_streamlit_server.py stop

退出码：0 成功；1 启动失败/健康超时；2 端口被非 Streamlit 进程占用；
3 停止失败。
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_ROOT = PROJECT_ROOT / "test_artifacts" / "e2e_streamlit"
POINTER_FILE = ARTIFACT_ROOT / ".server.json"

DEFAULT_PYTHON = r"D:\conda_envs\docverify-gpu\python.exe"
DEFAULT_APP = "langchain_app/app.py"
DEFAULT_PORT = 8502
DEFAULT_TIMEOUT = 180
HEALTH_POLL_INTERVAL = 2.0


def _emit(message: str) -> None:
    print(message, flush=True)


def _health_url(port: int) -> str:
    return f"http://127.0.0.1:{port}/_stcore/health"


def _check_health(port: int, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(_health_url(port), timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, socket.timeout, OSError):
        return False


def _pids_listening_on(port: int) -> list[int]:
    """Windows netstat 查找监听该端口的 PID（跨平台不可用时返回空）。

    netstat 输出为系统本地编码（GBK 等），按字节捕获后容错解码，
    所解析的 TCP/LISTENING/PID 字段均为 ASCII，不受影响。
    """
    if os.name != "nt":
        return []
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            timeout=15,
            check=False,
        )
        output = result.stdout.decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return []
    pids: list[int] = []
    for line in output.splitlines():
        parts = line.split()
        # TCP  127.0.0.1:8502  0.0.0.0:0  LISTENING  12345
        if len(parts) >= 5 and parts[3].upper() == "LISTENING":
            if parts[1].endswith(f":{port}"):
                try:
                    pids.append(int(parts[4]))
                except ValueError:
                    continue
    return sorted(set(pids))


def _kill_tree(pid: int) -> bool:
    if os.name == "nt":
        result = subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            capture_output=True,
            timeout=30,
            check=False,
        )
        return result.returncode == 0
    try:
        os.kill(pid, 9)
        return True
    except OSError:
        return False


def _read_pointer() -> dict | None:
    if not POINTER_FILE.exists():
        return None
    try:
        return json.loads(POINTER_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _tail(path: Path, lines: int = 40) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return f"(cannot read {path})"
    return "\n".join(content[-lines:])


def cmd_start(args: argparse.Namespace) -> int:
    python_exe = Path(args.python)
    if not python_exe.exists():
        _emit(f"[ERROR] python not found: {python_exe}（请确认 conda 环境，推荐 docverify-gpu）")
        return 1
    app_path = PROJECT_ROOT / args.app
    if not app_path.exists():
        _emit(f"[ERROR] app not found: {app_path}")
        return 1

    if _check_health(args.port):
        _emit(f"[WARN] port {args.port} already serving a healthy Streamlit; reuse it")
        _emit(f"url={_health_url(args.port).rsplit('/', 1)[0]}")
        _emit("[WARN] 该服务不是本脚本启动的，stop 将无法管理它；请勿重复启动")
        return 0
    if _pids_listening_on(args.port):
        _emit(f"[ERROR] port {args.port} occupied by a non-Streamlit process; stop it or use --port")
        return 2

    run_id = datetime.now().strftime("streamlit_%Y%m%d_%H%M%S")
    run_dir = ARTIFACT_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "server.log"

    command = [
        str(python_exe),
        "-m",
        "streamlit",
        "run",
        args.app,
        "--server.port",
        str(args.port),
        "--server.address",
        "127.0.0.1",
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
    ]
    _emit(f"[INFO] spawning: {' '.join(command)}")
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with log_path.open("wb") as log_file:
        process = subprocess.Popen(
            command,
            cwd=str(PROJECT_ROOT),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )

    pointer = {
        "pid": process.pid,
        "port": args.port,
        "app": args.app,
        "python": str(python_exe),
        "run_id": run_id,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "log": str(log_path),
    }
    (run_dir / "server.json").write_text(
        json.dumps(pointer, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    POINTER_FILE.write_text(
        json.dumps(pointer, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    _emit(f"[INFO] waiting for health endpoint (timeout {args.timeout}s)...")
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            _emit(f"[ERROR] streamlit exited early with code {process.returncode}")
            _emit(f"---- tail of {log_path} ----\n{_tail(log_path)}")
            POINTER_FILE.unlink(missing_ok=True)
            return 1
        if _check_health(args.port):
            _emit("[OK] streamlit is healthy")
            _emit(f"run_id={run_id}")
            _emit(f"url=http://127.0.0.1:{args.port}")
            _emit(f"log={log_path}")
            _emit(f"pid={process.pid}")
            _emit(f"run_dir={run_dir}")
            return 0
        time.sleep(HEALTH_POLL_INTERVAL)

    _emit(f"[ERROR] health check timed out after {args.timeout}s; killing process")
    _kill_tree(process.pid)
    POINTER_FILE.unlink(missing_ok=True)
    _emit(f"---- tail of {log_path} ----\n{_tail(log_path)}")
    return 1


def cmd_status(args: argparse.Namespace) -> int:
    pointer = _read_pointer()
    if pointer:
        _emit(
            f"[INFO] managed server: pid={pointer['pid']} port={pointer['port']} "
            f"run_id={pointer['run_id']}"
        )
    if _check_health(args.port):
        _emit(f"[OK] healthy: {_health_url(args.port)}")
        return 0
    _emit(f"[FAIL] not healthy: {_health_url(args.port)}")
    return 1


def cmd_stop(args: argparse.Namespace) -> int:
    pointer = _read_pointer()
    killed: list[int] = []
    if pointer:
        pid = int(pointer["pid"])
        _emit(f"[INFO] killing pid tree {pid} (run_id={pointer['run_id']})")
        if _kill_tree(pid):
            killed.append(pid)
        else:
            _emit(f"[WARN] taskkill failed for pid {pid}（进程可能已退出）")
        POINTER_FILE.unlink(missing_ok=True)
    else:
        _emit("[INFO] no managed server pointer; falling back to port lookup")

    if not _check_health(args.port):
        _emit("[OK] port is free")
        return 0

    for pid in _pids_listening_on(args.port):
        _emit(f"[INFO] fallback: killing pid {pid} listening on port {args.port}")
        _kill_tree(pid)
        killed.append(pid)

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and _check_health(args.port):
        time.sleep(1)
    if _check_health(args.port):
        _emit(f"[ERROR] port {args.port} still serving after stop attempts")
        return 3
    _emit("[OK] server stopped and port released")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--python",
        default=DEFAULT_PYTHON,
        help=f"conda 环境的 python.exe（默认 {DEFAULT_PYTHON}，即 docverify-gpu 环境）",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--app", default=DEFAULT_APP)
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="健康检查等待秒数")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("start", help="启动 streamlit 并等待健康检查通过")
    subparsers.add_parser("status", help="检查健康端点与管理状态")
    subparsers.add_parser("stop", help="按 PID 树终止服务并确认端口释放")
    return parser


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args()
    if args.command == "start":
        return cmd_start(args)
    if args.command == "stop":
        return cmd_stop(args)
    return cmd_status(args)


if __name__ == "__main__":
    sys.exit(main())
