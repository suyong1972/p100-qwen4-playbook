#!/usr/bin/env python3
"""零侵入 TCP 端口转发：把本机一个端口转发到 Strata 监听端口。

用途：Strata 默认 --access local 只绑 127.0.0.1，其他设备连不上。
     不重启 Strata、不改配置、不占显存，起个纯 TCP 代理即可远程访问。

支持 HTTP keep-alive 与 SSE 流式输出（逐字节双向 pipe）。

用法：
    python strata_tcp_proxy.py --listen 0.0.0.0 --listen-port 18080 \
        --target 127.0.0.1 --target-port 8080

仅用 Python 标准库，无第三方依赖。
"""
import argparse
import socket
import threading
import time


def log(msg):
    print(time.strftime("%F %T ") + str(msg), flush=True)


def pipe(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except Exception:
        pass
    try:
        dst.shutdown(socket.SHUT_WR)
    except Exception:
        pass


def handle(client, addr, target_host, target_port):
    upstream = None
    try:
        upstream = socket.create_connection((target_host, target_port), timeout=15)
        upstream.settimeout(None)
        client.settimeout(None)
        t1 = threading.Thread(target=pipe, args=(client, upstream), daemon=True)
        t2 = threading.Thread(target=pipe, args=(upstream, client), daemon=True)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
    except Exception as e:
        log(f"ERR from={addr} {e!r}")
    finally:
        for s in (upstream, client):
            try:
                if s:
                    s.close()
            except Exception:
                pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", default="0.0.0.0")
    ap.add_argument("--listen-port", type=int, default=18080)
    ap.add_argument("--target", default="127.0.0.1")
    ap.add_argument("--target-port", type=int, default=8080)
    args = ap.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((args.listen, args.listen_port))
    except OSError as e:
        log(f"BIND_FAIL {args.listen}:{args.listen_port} {e!r}")
        raise SystemExit(1)
    srv.listen(256)
    log(f"PROXY_READY {args.listen}:{args.listen_port} -> {args.target}:{args.target_port}")

    while True:
        try:
            client, addr = srv.accept()
        except Exception as e:
            log(f"ACCEPT_ERR {e!r}")
            time.sleep(0.5)
            continue
        threading.Thread(
            target=handle,
            args=(client, addr, args.target, args.target_port),
            daemon=True,
        ).start()


if __name__ == "__main__":
    main()
