#!/usr/bin/env python3
"""Diagnose SSH reachability and login for an ECS instance.

Usage:
    $env:SSH_PASS='********'
    python ssh-diagnose.py <host> [-u root] [--port 22]
"""
import argparse
import getpass
import os
import socket
import sys

import paramiko


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("host")
    ap.add_argument("-u", "--user", default="root")
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--timeout", type=float, default=6.0)
    args = ap.parse_args()

    pw = os.environ.get("SSH_PASS") or getpass.getpass("Password: ")

    print(f"[1] TCP {args.host}:{args.port}")
    sock = socket.socket()
    sock.settimeout(args.timeout)
    try:
        sock.connect((args.host, args.port))
        banner = sock.recv(256).decode(errors="replace").strip()
        print("    TCP OK |", banner)
        sock.close()
    except socket.timeout:
        print("    TIMEOUT: 22 不可达（安全组未放行 / 实例未运行 / 公网 IP 不对）")
        return 2
    except ConnectionRefusedError:
        print("    REFUSED: 主机可达但 22 未监听（sshd 未运行）")
        return 3
    except OSError as exc:
        print("    NET ERROR:", exc)
        return 4

    print(f"[2] 登录 {args.user}@{args.host}")
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        cli.connect(
            args.host,
            port=args.port,
            username=args.user,
            password=pw,
            timeout=args.timeout,
            banner_timeout=args.timeout,
            auth_timeout=args.timeout,
            allow_agent=False,
            look_for_keys=False,
        )
    except paramiko.AuthenticationException:
        print("    AUTH FAILED: 用户名/密码不对，或 sshd 禁用了密码登录或 root 密码登录")
        return 5
    except paramiko.SSHException as exc:
        print("    SSH ERROR:", exc)
        return 6
    except OSError as exc:
        print("    NET ERROR:", exc)
        return 7

    print("    LOGIN OK")
    checks = [
        "whoami; hostname; . /etc/os-release; echo $PRETTY_NAME",
        "hostname -I",
        "ss -tlnp 2>/dev/null | grep -E ':22 ' || netstat -tlnp 2>/dev/null | grep ':22 '",
        "grep -E '^\\s*(PermitRootLogin|PasswordAuthentication|PubkeyAuthentication|Port|ListenAddress)' /etc/ssh/sshd_config; ls /etc/ssh/sshd_config.d/ 2>/dev/null && grep -Rv '^#' /etc/ssh/sshd_config.d/ 2>/dev/null",
        "systemctl is-active ssh sshd 2>/dev/null; (ufw status 2>/dev/null || echo 'ufw: n/a')",
    ]
    for cmd in checks:
        print("    $", cmd)
        _, out, err = cli.exec_command(cmd, timeout=args.timeout)
        print("    " + (out.read().decode(errors="replace").strip() or "(empty)"))
        e = err.read().decode(errors="replace").strip()
        if e:
            print("    ERR:", e)
    cli.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
