#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pianku_no_pkg_guard.py —— 拾影片库桶「安装包/补丁禁止入库」闸门（云端，零下行）。

规则（2026-12-24 定）：拾影三端安装包一律走 GitHub Release，COS 桶里不许再出现 .apk/.patch。
本闸门每次巡检都列一遍桶（list 请求，几乎零成本），发现 .apk/.patch 立即删除并让 job 变红告警。

退出码：0=桶里干净；1=发现并已删除安装包/补丁（红=有人又往 COS 传了，必须查是谁）。
"""
import os
import sys

from qcloud_cos import CosConfig, CosS3Client

BUCKET = "pianku-data-1477241622"
REGION = "ap-guangzhou"
BAD_SUFFIX = (".apk", ".patch", ".apks", ".apkm")


def main():
    sid = os.environ.get("COS_SECRET_ID")
    skey = os.environ.get("COS_SECRET_KEY")
    if not sid or not skey:
        print("SKIP 无 COS 凭据")
        return 0
    cli = CosS3Client(CosConfig(Region=REGION, SecretId=sid, SecretKey=skey, Scheme="https"))

    found = []
    marker = ""
    total = 0
    while True:
        r = cli.list_objects(Bucket=BUCKET, Prefix="", Marker=marker, MaxKeys=1000)
        for o in r.get("Contents", []) or []:
            total += 1
            k = o["Key"]
            if k.lower().endswith(BAD_SUFFIX):
                found.append((k, int(o["Size"]), o["LastModified"]))
        if r.get("IsTruncated") == "true":
            marker = r["NextMarker"]
        else:
            break

    print("扫描对象 %d 个，命中安装包/补丁 %d 个" % (total, len(found)))
    for k, size, lm in sorted(found, key=lambda x: -x[1])[:50]:
        print("  %10.1f MB  %s  %s" % (size / 1048576.0, lm, k))

    if not found:
        print("OK 桶内 .apk/.patch = 0（安装包只许走 GitHub Release）")
        return 0

    deleted = 0
    for k, _s, _lm in found:
        try:
            cli.delete_object(Bucket=BUCKET, Key=k)
            deleted += 1
        except Exception as e:
            print("DELFAIL %s %s" % (k, str(e)[:120]))
    print("BREACH 已删除 %d/%d 个；安装包不许进 COS，请查是哪个脚本/账号传的（凭据/cos.json 的 root 段与历史 publish_* 脚本重点查）" % (deleted, len(found)))
    return 1


if __name__ == "__main__":
    sys.exit(main())
