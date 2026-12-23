#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rebuild_matches_all.py（云端版，云主机 cron）
全量比赛表回灌：读热区 data/matches.js，按其已有比分回填 data/matches_all.js 的空行（幂等、只补不覆盖）。
云端化要点（2026-12-23）：
  - 条件读：先 HEAD 取 ETag，与本地 cache 的 etag 相同 → 直接读本地副本（零下行）；
    不同则 GET 带 If-None-Match，304 也零下行；只有真变才落盘并回写。
  - 只有 filled/removed 非零才 PUT，改完立即 purge EdgeOne 的两个 URL。
  - 日志写 /home/user/zuji/audit/rebuild_matches_all.log（cron 重定向同文件时由调用方决定，这里自管）。
"""
import gzip, json, os, re, sys, time

from qcloud_cos import CosConfig, CosS3Client
from qcloud_cos.cos_exception import CosServiceError

BASE = os.environ.get("ZUJI_BASE", "/home/user/zuji")
CRED = os.path.join(BASE, ".cos_creds.json")
CACHE = os.path.join(BASE, "cache")
LOG = os.path.join(BASE, "audit", "rebuild_matches_all.log")
KEYS = ("data/matches.js", "data/matches_all.js")


def creds():
    if os.environ.get("COS_SECRET_ID") and os.environ.get("COS_SECRET_KEY"):
        return {"COS_SECRET_ID": os.environ["COS_SECRET_ID"], "COS_SECRET_KEY": os.environ["COS_SECRET_KEY"],
                "BUCKET": os.environ.get("COS_BUCKET", "match-tracker-site-1477241622"),
                "REGION": os.environ.get("COS_REGION", "ap-chengdu"),
                "ZONE": os.environ.get("EDGEONE_ZONE_ID", "zone-3vwb2c0x9b9u")}
    return json.load(open(CRED, encoding="utf-8"))


def parse_js(txt):
    pre, rest = txt.split("=", 1)
    return json.loads(rest.strip().rstrip(";")), pre


def load(cli, bucket, key):
    """返回 (arr, prefix, gz_remote, cache_control, from_cache)"""
    cache = os.path.join(CACHE, key.replace("/", "_") + ".bin")
    etagf = cache + ".etag"
    h = {str(k).lower(): v for k, v in cli.head_object(Bucket=bucket, Key=key).items()}
    etag = h["etag"]
    gz_remote = (h.get("content-encoding") or "").lower() == "gzip"
    cc = h.get("cache-control")
    if os.path.exists(cache) and os.path.exists(etagf):
        old = open(etagf, encoding="utf-8").read().strip()
        if old == etag:
            raw = open(cache, "rb").read()
            if gz_remote:
                raw = gzip.decompress(raw)
            arr, pre = parse_js(raw.decode("utf-8"))
            return arr, pre, gz_remote, cc, True
    try:
        r = cli.get_object(Bucket=bucket, Key=key, IfNoneMatch=etag)
        stored = r["Body"].get_raw_stream().read()
    except IOError:  # SDK 在 304（无 body 头）时抛 IOError：等价“未变”
        if not os.path.exists(cache):  # 没有本地副本就不能算未变：无条件下载一次
            r = cli.get_object(Bucket=bucket, Key=key)
            stored = r["Body"].get_raw_stream().read()
            os.makedirs(CACHE, exist_ok=True)
            open(cache, "wb").write(stored)
            open(cache + ".etag", "w", encoding="utf-8").write(etag)
            raw = gzip.decompress(stored) if gz_remote else stored
            arr, pre = parse_js(raw.decode("utf-8"))
            return arr, pre, gz_remote, cc, False
        raw = open(cache, "rb").read()
        if gz_remote:
            raw = gzip.decompress(raw)
        arr, pre = parse_js(raw.decode("utf-8"))
        return arr, pre, gz_remote, cc, True
    os.makedirs(CACHE, exist_ok=True)
    open(cache, "wb").write(stored)
    open(etagf, "w", encoding="utf-8").write(etag)
    raw = gzip.decompress(stored) if gz_remote else stored
    arr, pre = parse_js(raw.decode("utf-8"))
    return arr, pre, gz_remote, cc, False


def purge(c, urls):
    from tencentcloud.common import credential
    from tencentcloud.common.profile.client_profile import ClientProfile
    from tencentcloud.common.profile.http_profile import HttpProfile
    from tencentcloud.teo.v20220901 import teo_client, models
    cred = credential.Credential(c["COS_SECRET_ID"], c["COS_SECRET_KEY"])
    cp = ClientProfile(); hp = HttpProfile(); hp.endpoint = "teo.tencentcloudapi.com"; cp.httpProfile = hp
    cli = teo_client.TeoClient(cred, "ap-guangzhou", cp)
    req = models.CreatePurgeTaskRequest(); req.ZoneId = c["ZONE"]; req.Type = "purge_url"; req.Targets = urls
    return cli.CreatePurgeTask(req).JobId


def main():
    c = creds()
    cli = CosS3Client(CosConfig(Region=c["REGION"], SecretId=c["COS_SECRET_ID"],
                                SecretKey=c["COS_SECRET_KEY"], Scheme="https"))
    hot, _, _, _, hot_cache = load(cli, c["BUCKET"], "data/matches.js")
    allm, pre, gz, cc, all_cache = load(cli, c["BUCKET"], "data/matches_all.js")

    scored = {(m.get("date"), m.get("home"), m.get("away")): m for m in hot if m.get("score")}
    filled = 0
    for m in allm:
        s = scored.get((m.get("date"), m.get("home"), m.get("away")))
        if s and not m.get("score"):
            m["score"] = s["score"].replace("-", ":")
            m["ended"] = bool(s.get("ended"))
            if s.get("goals"):
                m["goals"] = s["goals"]
            filled += 1
    keys_scored = {(m.get("date"), m.get("home"), m.get("away")) for m in allm if m.get("score")}
    kept = [m for m in allm
            if not ((m.get("date"), m.get("home"), m.get("away")) in keys_scored
                    and not m.get("score") and not m.get("ended"))]
    removed = len(allm) - len(kept)

    if filled == 0 and removed == 0:
        print("OK no-change (hot=%s all=%s)" % ("cache" if hot_cache else "net",
                                                "cache" if all_cache else "net"))
        return 0

    body = (pre + "=" + json.dumps(kept, ensure_ascii=False, separators=(",", ":"))).encode("utf-8")
    kw = dict(Bucket=c["BUCKET"], Key="data/matches_all.js",
              Body=gzip.compress(body, 6) if gz else body,
              ContentType="application/javascript",
              CacheControl=cc or "public, max-age=60, s-maxage=300")
    if gz:
        kw["ContentEncoding"] = "gzip"
    cli.put_object(**kw)
    # 本地缓存随即置空 etag，下一轮强制按新值判断
    etagf = os.path.join(CACHE, "data_matches_all.js.bin.etag")
    if os.path.exists(etagf):
        os.remove(etagf)
    try:
        job = purge(c, ["https://bxgj2030.top/data/matches_all.js"])
        print("OK filled=%d removed=%d rows=%d purge=%s" % (filled, removed, len(kept), job))
    except Exception as e:
        print("WARN purge 未提交: %r" % (e,))
        print("OK filled=%d removed=%d rows=%d purge=FAIL" % (filled, removed, len(kept)))
    return 0


if __name__ == "__main__":
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        rc = main()
        line = stamp + " rc=%d" % rc
    except Exception as e:
        line = stamp + " FAIL %r" % (e,)
        rc = 1
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)
    sys.exit(rc)
