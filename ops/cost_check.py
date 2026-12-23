#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cost_check.py（云端版账单巡检）：读 bill_daily_json.js 产出的日账 JSON，按查账手册基线逐桶比对。
基线（元/日，来自 docs/查账手册.md）：
  site  : 外网下行 0.013–0.028（上限 0.030）、回源 0.001–0.018、读 0.005–0.010、写 0.007–0.018
  pianku: 外网下行 0.011–0.012（上限 0.015）、回源 0.004–0.007、读 0.001–0.004、写 0.000–0.007
破上限 → 打印 BREACH 并以退出码 1 结束（Actions 该 run 变红），正常 → 打印 OK。
"""
import glob
import json
import os
import sys

BUCKETS = {
    "site": "match-tracker-site-1477241622",
    "pianku": "pianku-data-1477241622",
}
LIMIT = {
    "site": {"外网下行流量": 0.030, "回源流量": 0.018, "CDN读取": 0.010, "CDN写入": 0.018},
    "pianku": {"外网下行流量": 0.015, "回源流量": 0.007, "CDN读取": 0.004, "CDN写入": 0.007},
}


def pick(audit_dir):
    files = sorted(glob.glob(os.path.join(audit_dir, "费用-日账-*.json")))
    if not files:
        raise SystemExit("no 费用-日账 json in %s" % audit_dir)
    return files[-1]


def main():
    audit_dir = os.environ.get("AUDIT_DIR", os.path.join(os.getcwd(), "collab", "audit"))
    p = pick(audit_dir)
    d = json.load(open(p, encoding="utf-8"))
    date = d.get("date")
    items = d.get("items") or {}
    print("日账 %s 总 %s 分  余额 %s 分  文件 %s" % (date, d.get("total_fen"), d.get("balance_fen"), os.path.basename(p)))
    breach = []
    for name, bid in BUCKETS.items():
        sub = items.get(bid) or {}
        if not sub:
            print("  %-6s 无记录" % name)
            continue
        tot = sum(sub.values())
        print("  %-6s 合计 %.4f 元" % (name, tot))
        for item, cap in LIMIT[name].items():
            amt = 0.0
            for k, v in sub.items():
                if item in k:
                    amt += v
            if amt == 0 and item not in sub:
                continue
            flag = ""
            if amt > cap:
                flag = "  <== BREACH 上限 %.3f" % cap
                breach.append("%s/%s %.4f>%.3f" % (name, item, amt, cap))
            print("    %-12s %.4f%s" % (item, amt, flag))
    if breach:
        print("BREACH " + " | ".join(breach))
        return 1
    print("OK 全桶未破上限")
    return 0


if __name__ == "__main__":
    sys.exit(main())
