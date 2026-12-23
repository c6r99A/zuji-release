#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pianku_header_guard.py（云端版）：拾影回源大户缓存头守护（幂等）
背景：library.json / plan.json 的 Cache-Control 被拾影写端重传时打回 max-age=60，导致 pianku 回源偏高。
做法：HEAD 三个对象，头不对就 copy_object 改回目标值并 purge 对应 CDN 路径；头对就零写请求。
云端化：原脚本用本地 node edgeone_purge.js，这里改成 tencentcloud teo SDK 直刷，便于 Actions 跑。
"""
import os
import sys
import time

from qcloud_cos import CosConfig, CosS3Client

B = "pianku-data-1477241622"
REGION = "ap-guangzhou"
ZONE = os.environ.get("EDGEONE_ZONE_ID", "zone-3vwb2c0x9b9u")
HOST = "https://shiying.bxgj2030.top/"
TARGET = {
    "library.json": "public, max-age=300, s-maxage=300",
    "plan.json": "public, max-age=300, s-maxage=300",
    "lib2.html": "public, max-age=600, s-maxage=600",
}


def purge(urls):
    from tencentcloud.common import credential
    from tencentcloud.common.profile.client_profile import ClientProfile
    from tencentcloud.common.profile.http_profile import HttpProfile
    from tencentcloud.teo.v20220901 import teo_client, models
    cred = credential.Credential(os.environ["COS_SECRET_ID"], os.environ["COS_SECRET_KEY"])
    cp = ClientProfile(); hp = HttpProfile(); hp.endpoint = "teo.tencentcloudapi.com"; cp.httpProfile = hp
    cli = teo_client.TeoClient(cred, "ap-guangzhou", cp)
    req = models.CreatePurgeTaskRequest(); req.ZoneId = ZONE; req.Type = "purge_url"; req.Targets = urls
    return cli.CreatePurgeTask(req).JobId


def main():
    sid = os.environ["COS_SECRET_ID"]; key = os.environ["COS_SECRET_KEY"]
    c = CosS3Client(CosConfig(Region=REGION, SecretId=sid, SecretKey=key, Scheme="https"))
    fixed = []
    for k, cc in TARGET.items():
        try:
            h = {str(x).lower(): v for x, v in c.head_object(Bucket=B, Key=k).items()}
        except Exception as e:
            print("HEAD-FAIL %s %s" % (k, str(e)[:80]))
            continue
        cur = h.get("cache-control") or ""
        if cur.strip() == cc:
            continue
        kw = dict(Bucket=B, Key=k, CopySource={"Bucket": B, "Key": k, "Region": REGION},
                  CopyStatus="Replaced", CacheControl=cc,
                  ContentType=h.get("content-type") or "application/json")
        ce = h.get("content-encoding")
        if ce:
            kw["ContentEncoding"] = ce
        c.copy_object(**kw)
        h2 = {str(x).lower(): v for x, v in c.head_object(Bucket=B, Key=k).items()}
        fixed.append((k, cur, h2.get("cache-control")))
    if not fixed:
        print("OK no-change")
        return 0
    try:
        job = purge([HOST + k for k, _, _ in fixed])
        print("purge JobId %s" % job)
    except Exception as e:
        print("WARN purge: %r" % (e,))
    print("FIXED " + " | ".join("%s: %s -> %s" % (k, a, b) for k, a, b in fixed))
    return 0


if __name__ == "__main__":
    t0 = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        rc = main()
    except Exception as e:
        print("%s FAIL %r" % (t0, e)); rc = 1
    sys.exit(rc)
