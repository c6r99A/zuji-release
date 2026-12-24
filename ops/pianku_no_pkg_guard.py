#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pianku_no_pkg_guard.py —— 「安装包/补丁禁止入库」双桶闸门（云端，零下行）。

规则（2026-12-24 定，2026-12-24 加足记桶）：
1. 拾影桶 pianku-data：任何 .apk/.patch/.apks/.apkm 一律不许出现 → 删除 + 红告警（走 GitHub Release）。
2. 足记桶 match-tracker-site：只允许 `update/` 下保留 1 个当前版 .apk 作 CDN 兜底镜像；
   其它位置（archive/、download/、根目录等）的安装包/补丁一律删除；
   `update/` 下多于 1 个则只保留最新 1 个、删除其余，并红告警（说明有人直传了旧包）。

退出码：0=两桶干净；1=发现并已删除（红=有人又往 COS 传了，必须查是谁）。
"""
import os
import sys

from qcloud_cos import CosConfig, CosS3Client

BAD_SUFFIX = (".apk", ".patch", ".apks", ".apkm")
SITE_BUCKET = "match-tracker-site-1477241622"
SITE_REGION = "ap-chengdu"
SITE_MIRROR_PREFIX = "update/"
PIANKU_BUCKET = "pianku-data-1477241622"
PIANKU_REGION = "ap-guangzhou"


def scan(cli, bucket):
    rows = []
    marker = ""
    total = 0
    while True:
        r = cli.list_objects(Bucket=bucket, Prefix="", Marker=marker, MaxKeys=1000)
        for o in r.get("Contents", []) or []:
            total += 1
            k = o["Key"]
            if k.lower().endswith(BAD_SUFFIX):
                rows.append((k, int(o["Size"]), o["LastModified"]))
        if r.get("IsTruncated") == "true":
            marker = r["NextMarker"]
        else:
            break
    return total, rows


def drop(cli, bucket, keys):
    n = 0
    for k in keys:
        try:
            cli.delete_object(Bucket=bucket, Key=k)
            print("  DEL %s" % k)
            n += 1
        except Exception as e:
            print("  DELFAIL %s %s" % (k, str(e)[:120]))
    return n


def main():
    sid = os.environ.get("COS_SECRET_ID")
    skey = os.environ.get("COS_SECRET_KEY")
    if not sid or not skey:
        print("SKIP 无 COS 凭据")
        return 0

    breach = 0

    # ---- 拾影桶：零容忍 ----
    cli = CosS3Client(CosConfig(Region=PIANKU_REGION, SecretId=sid, SecretKey=skey, Scheme="https"))
    total, rows = scan(cli, PIANKU_BUCKET)
    print("[拾影 %s] 扫描对象 %d 个，命中安装包/补丁 %d 个" % (PIANKU_BUCKET, total, len(rows)))
    for k, size, lm in sorted(rows, key=lambda x: -x[1])[:50]:
        print("  %10.1f MB  %s  %s" % (size / 1048576.0, lm, k))
    if rows:
        breach += len(rows)
        print("BREACH 拾影桶出现安装包/补丁，删除 %d/%d 个；安装包只许走 GitHub Release，请查是哪个脚本/账号传的" % (drop(cli, PIANKU_BUCKET, [r[0] for r in rows]), len(rows)))
    else:
        print("OK 拾影桶 .apk/.patch = 0（安装包只许走 GitHub Release）")

    # ---- 足记桶：仅允许 update/ 下 1 个兜底镜像 ----
    cli2 = CosS3Client(CosConfig(Region=SITE_REGION, SecretId=sid, SecretKey=skey, Scheme="https"))
    total2, rows2 = scan(cli2, SITE_BUCKET)
    print("[足记 %s] 扫描对象 %d 个，命中安装包/补丁 %d 个" % (SITE_BUCKET, total2, len(rows2)))
    mirror = [r for r in rows2 if r[0].startswith(SITE_MIRROR_PREFIX)]
    others = [r for r in rows2 if not r[0].startswith(SITE_MIRROR_PREFIX)]
    if others:
        breach += len(others)
        print("BREACH 足记桶 update/ 以外出现安装包/补丁 %d 个（只允许 update/ 一个兜底镜像），删除中" % len(others))
        drop(cli2, SITE_BUCKET, [r[0] for r in others])
    if len(mirror) > 1:
        keep = sorted(mirror, key=lambda x: x[2])[-1]
        extra = [r[0] for r in mirror if r[0] != keep[0]]
        breach += len(extra)
        print("BREACH update/ 下有 %d 个安装包（只许 1 个），保留 %s，删除其余" % (len(mirror), keep[0]))
        drop(cli2, SITE_BUCKET, extra)
    if not mirror and not others:
        print("OK 足记桶 .apk/.patch = 0")
    elif len(mirror) == 1:
        print("OK 足记桶仅保留兜底镜像 %s（%.2f MB）" % (mirror[0][0], mirror[0][1] / 1048576.0))

    return 1 if breach else 0


if __name__ == "__main__":
    sys.exit(main())
