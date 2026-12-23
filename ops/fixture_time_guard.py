#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fixture_time_guard.py（云端版，云主机 cron，每日 1 次）
用 ESPN 真实开球时间校正足记赛程（北京时间）。
云端化要点（2026-12-23）：
  - 频率降到每日 1 次（赛程改期属低频事件；赛前 24h 内仍有 live 轮兜底），ESPN 请求从 240/天降到 ≤18/天。
  - 只比对「当月 ±1 个月」的窗口：cron 日历里只有近期会改期；赛季全量校准属一次性动作，不做日跑。
  - 队名映射改为读本地 json（由本机脚本从 Worker 队名表生成后上传 COS ops/ 同步），不再解析 Worker 源码。
  - 改了就 PUT + purge，未改零写请求。
"""
import gzip, json, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

from qcloud_cos import CosConfig, CosS3Client

BASE = os.environ.get("ZUJI_BASE", "/home/user/zuji")
CRED = os.path.join(BASE, ".cos_creds.json")
NAMEMAP = os.path.join(BASE, "team_name_map.json")
LOG = os.path.join(BASE, "audit", "fixture_time_guard.log")

LEAGUES = {"英超": "eng.1", "西甲": "esp.1", "德甲": "ger.1",
           "意甲": "ita.1", "法甲": "fra.1", "欧冠": "uefa.champions"}
ALIAS = {"皇马": "皇家马德里", "巴萨": "巴塞罗那", "马竞": "马德里竞技", "国米": "国际米兰",
         "拜仁": "拜仁慕尼黑", "多特": "多特蒙德", "药厂": "勒沃库森", "门兴": "门兴格拉德巴赫",
         "矿工": "顿涅茨克矿工", "巴黎": "巴黎圣日耳曼", "热刺": "托特纳姆热刺", "纽卡": "纽卡斯尔联",
         "尤文": "尤文图斯", "不莱梅": "云达不莱梅"}
THRESH = 1800  # 偏差 ≥30 分钟才改


def canon(n):
    return ALIAS.get(n, n)


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg
    print(line)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def months_window():
    now = datetime.now(timezone(timedelta(hours=8)))
    out = []
    for off in (-1, 0, 1):
        m = now.month + off
        y = now.year
        if m < 1:
            m += 12; y -= 1
        elif m > 12:
            m -= 12; y += 1
        out.append("%04d%02d" % (y, m))
    return out


def espn_events(nm):
    ev = {}
    for comp, slug in LEAGUES.items():
        for mon in months_window():
            url = "https://site.api.espn.com/apis/site/v2/sports/soccer/%s/scoreboard?dates=%s" % (slug, mon)
            try:
                with urllib.request.urlopen(url, timeout=25) as r:
                    j = json.load(r)
            except Exception as e:
                log("WARN espn %s %s: %r" % (comp, mon, e))
                continue
            for e in j.get("events", []):
                comps = (e.get("competitions") or [{}])[0]
                cs = comps.get("competitors") or []
                home = next((x for x in cs if x.get("homeAway") == "home"), None)
                away = next((x for x in cs if x.get("homeAway") == "away"), None)
                if not home or not away:
                    continue
                h = nm.get(home["team"]["displayName"], home["team"]["displayName"])
                a = nm.get(away["team"]["displayName"], away["team"]["displayName"])
                ev.setdefault((comp, canon(h), canon(a)), []).append(e["date"])
    return ev


def beijing(utc_s):
    d = datetime.strptime(utc_s, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
    return (d + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")


def main(dry=False):
    nm = json.load(open(NAMEMAP, encoding="utf-8"))
    ev = espn_events(nm)
    log("espn keys=%d name_map=%d months=%s" % (len(ev), len(nm), ",".join(months_window())))

    if os.environ.get("COS_SECRET_ID") and os.environ.get("COS_SECRET_KEY"):
        c = {"COS_SECRET_ID": os.environ["COS_SECRET_ID"], "COS_SECRET_KEY": os.environ["COS_SECRET_KEY"],
             "BUCKET": os.environ.get("COS_BUCKET", "match-tracker-site-1477241622"),
             "REGION": os.environ.get("COS_REGION", "ap-chengdu"),
             "ZONE": os.environ.get("EDGEONE_ZONE_ID", "zone-3vwb2c0x9b9u")}
    else:
        c = json.load(open(CRED, encoding="utf-8"))
    cli = CosS3Client(CosConfig(Region=c["REGION"], SecretId=c["COS_SECRET_ID"],
                                SecretKey=c["COS_SECRET_KEY"], Scheme="https"))
    changed_total = 0
    fixed_hot = fixed_all = False
    for key, use_gz, cc in (("data/matches.js", False, "public, max-age=30, s-maxage=120"),
                            ("data/matches_all.js", True, "public, max-age=60, s-maxage=300")):
        raw = cli.get_object(Bucket=c["BUCKET"], Key=key)["Body"].get_raw_stream().read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        txt = raw.decode("utf-8")
        prefix, body = txt.split("=", 1)
        arr = json.loads(body.strip().rstrip(";"))
        n = 0
        for m in arr:
            cands = ev.get((m.get("comp"), canon(m.get("home", "")), canon(m.get("away", ""))))
            if not cands:
                continue
            bw = datetime.strptime(m["date"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone(timedelta(hours=8)))
            best, bd = None, 1e18
            for cs in cands:
                d = datetime.strptime(cs, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
                diff = abs((d - bw).total_seconds())
                if diff < bd:
                    bd, best = diff, cs
            if bd >= THRESH:
                m["date"] = beijing(best)
                n += 1
        if n == 0:
            log("%s: no-change" % key)
            continue
        log("%s: FIXED %d fixtures" % (key, n))
        changed_total += n
        if dry:
            continue
        new_txt = prefix + "=" + json.dumps(arr, ensure_ascii=False, separators=(",", ":"))
        if use_gz:
            cli.put_object(Bucket=c["BUCKET"], Key=key, Body=gzip.compress(new_txt.encode("utf-8"), 6),
                           ContentType="application/javascript; charset=utf-8",
                           ContentEncoding="gzip", CacheControl=cc)
            fixed_all = True
        else:
            cli.put_object(Bucket=c["BUCKET"], Key=key, Body=new_txt.encode("utf-8"),
                           ContentType="application/javascript; charset=utf-8", CacheControl=cc)
            fixed_hot = True

    if changed_total and not dry:
        try:
            from tencentcloud.common import credential
            from tencentcloud.common.profile.client_profile import ClientProfile
            from tencentcloud.common.profile.http_profile import HttpProfile
            from tencentcloud.teo.v20220901 import teo_client, models
            cred = credential.Credential(c["COS_SECRET_ID"], c["COS_SECRET_KEY"])
            cp = ClientProfile(); hp = HttpProfile(); hp.endpoint = "teo.tencentcloudapi.com"; cp.httpProfile = hp
            teo = teo_client.TeoClient(cred, "ap-guangzhou", cp)
            req = models.CreatePurgeTaskRequest(); req.ZoneId = c["ZONE"]; req.Type = "purge_url"
            t = []
            if fixed_hot:
                t.append("https://bxgj2030.top/data/matches.js")
            if fixed_all:
                t.append("https://bxgj2030.top/data/matches_all.js")
            req.Targets = t
            log("purge JobId %s targets=%d" % (teo.CreatePurgeTask(req).JobId, len(t)))
        except Exception as e:
            log("ERROR purge: %r" % (e,))
    log("done changed=%d" % changed_total)


if __name__ == "__main__":
    main(dry="--dry" in sys.argv)
