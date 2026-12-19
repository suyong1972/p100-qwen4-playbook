#!/usr/bin/env python3
"""以独立进程组启动常驻服务，避免被启动它的会话/后台任务回收。

问题背景：
    用 shell 后台任务或 agent 的 run_in_background 启动 Strata/代理时，
    CLI 退出后子进程挂在该任务进程组里，任务被清理时会被连带 kill，
    用户端表现为 Failed to fetch / network error。

解决：用 CREATE_NEW_PROCESS_GROUP 让子进程脱离当前进程组。

用法：
    python start_detached.py -- <命令及参数>
    例如：
        python start_detached.py -- python stratum_proxy.py --listen-port 18080

仅 Windows 使用进程组标志；其他平台退化为普通启动。
"""
import argparse
import os
import subprocess
import sys
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default="detached.log", help="子进程输出日志路径")
    ap.add_argument("cmd", nargs=argparse.REMAINDER, help="要启动的命令及参数")
    args = ap.parse_args()

    if not args.cmd:
        raise SystemExit("用法: python start_detached.py [--log FILE] -- <command> [args...]")

    env = os.environ.copy()
    log = open(args.log, "ab", buffering=0)

    flags = 0
    if sys.platform == "win32":
        # 脱离当前进程组；不要加 DETACHED_PROCESS（会剥掉 stdio 导致 setup 子进程失败）
        flags = 0x00000200  # CREATE_NEW_PROCESS_GROUP

    p = subprocess.Popen(
        args.cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )
    print(f"STARTED_PID={p.pid}")
    print(f"LOG={os.path.abspath(args.log)}")


if __name__ == "__main__":
    main()
