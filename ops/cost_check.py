#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cost_check.py（云端版账单巡检 v2）：读 bill_daily_json.js 产出的日账 JSON，按查账手册基线逐桶比对。
基线（元/日，来自 docs/查账手册.md）：
  site  : 外网下行 0.013–0.028（上限 0.030）、回源 0.001–0.018、读 0.005–0.010、写 0.007–0.018
  pianku: 外网下行 0.011–0.012（上限 0.015）、回源 0.004–0.007、读 0.001–0.004、写 0.000–0.007
分级（v2 改动）：
  超上限但 ≤2 倍  → WARN，打印 <== WARN 并退出码 0（告警线，手册 §0C：2 倍为告警线）
  超上限 >2 倍    → BREACH，打印 <== BREACH 并退出码 1（Actions 该 run 变红，需归因）
理由：单日一次性发版/一次性搬运会让 run 天天红，红多了就没人看；红只留给真正越界 2 倍以上的账。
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
WARN_TIMES = 2.0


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
    warn = []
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
            if amt > cap * WARN_TIMES:
                flag = "  <== BREACH 上限 %.3f 的 %.1f 倍" % (cap, amt / cap)
                breach.append("%s/%s %.4f>%.3fx%.0f" % (name, item, amt, cap, WARN_TIMES))
            elif amt > cap:
                flag = "  <== WARN 上限 %.3f 的 %.1f 倍" % (cap, amt / cap)
                warn.append("%s/%s %.4f>%.3f" % (name, item, amt, cap))
            print("    %-12s %.4f%s" % (item, amt, flag))
    if breach:
        print("BREACH " + " | ".join(breach))
        return 1
    if warn:
        print("WARN " + " | ".join(warn))
    print("OK 无越界 %.0f 倍的账" % WARN_TIMES)
    return 0


if __name__ == "__main__":
    sys.exit(main())
