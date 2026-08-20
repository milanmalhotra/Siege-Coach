"""
Admin CLI for the proxy's invite codes. Runs against the same SQLite file the service uses
(PROXY_DB_PATH, default proxy.sqlite), so run it on the host or against a copied file.

  python -m siege_coach_proxy.admin new-code "milan's friend" [--tokens N] [--r6data N]
  python -m siege_coach_proxy.admin list
  python -m siege_coach_proxy.admin revoke <code>
  python -m siege_coach_proxy.admin usage [--days N]
"""

import argparse
import os

from siege_coach_proxy.store import DEFAULT_R6DATA_CAP, DEFAULT_TOKEN_CAP, Store


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="proxy-admin")
    parser.add_argument("--db", default=os.getenv("PROXY_DB_PATH", "proxy.sqlite"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new-code")
    p_new.add_argument("label")
    p_new.add_argument("--tokens", type=int, default=DEFAULT_TOKEN_CAP)
    p_new.add_argument("--r6data", type=int, default=DEFAULT_R6DATA_CAP)

    sub.add_parser("list")

    p_rev = sub.add_parser("revoke")
    p_rev.add_argument("code")

    p_use = sub.add_parser("usage")
    p_use.add_argument("--days", type=int, default=7)

    args = parser.parse_args(argv)
    store = Store(args.db)

    if args.cmd == "new-code":
        print(store.create_code(args.label, args.tokens, args.r6data))
    elif args.cmd == "list":
        for c in store.list_codes():
            flag = " (revoked)" if c["revoked"] else ""
            print(f"{c['code']}  {c['label']}  tokens/day={c['daily_token_cap']}  "
                  f"r6data/day={c['daily_r6data_cap']}{flag}")
    elif args.cmd == "revoke":
        print("revoked" if store.revoke_code(args.code) else "no such code")
    elif args.cmd == "usage":
        for u in store.usage_report(args.days):
            print(f"{u['day']}  {u['label']:<24} tokens={u['tokens']:<8} "
                  f"llm_calls={u['llm_calls']:<4} r6data_calls={u['r6data_calls']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
