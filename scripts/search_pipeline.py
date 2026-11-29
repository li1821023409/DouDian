#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按关键词搜索短视频榜 → 下载前 N 名的短视频 → 统一千川规格 → 上传千川并打标签。

一条命令跑完整个「搜索式」工作流（区别于按全站榜单跑的 run_pipeline.py）：

    python scripts/search_pipeline.py --keyword 亚甲基蓝 --top 2
    python scripts/search_pipeline.py --keyword 亚甲基蓝 --top 2 --videos 5
    python scripts/search_pipeline.py --keyword 亚甲基蓝 --top 2 --no-upload   # 只下不传
    python scripts/search_pipeline.py --keyword 亚甲基蓝 --top 2 --dry-run     # 只打印计划

步骤：
    ① search_rank_videos.py   搜索 + 读页面数据 + 解析真实 mp4 地址（不用插件）
    ② download_rank_videos.py 按商品建文件夹下载视频与主图
    ③ qianchuan.py            原地统一为巨量千川素材规格
    ④ qianchuan_upload.py     逐商品上传 + 打标签（一个传完再传下一个）

产物：`带货短视频/<商品名>/`、`商品数据/搜索_<关键词>.json`
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

PROJ = Path(r"D:\Data\DouDian")
SCRIPTS = PROJ / "scripts"
ROOT = PROJ / "带货短视频"
DATA = PROJ / "商品数据"
MANIFEST = ROOT / "_下载清单.json"


def run(cmd: list[str], desc: str, dry: bool = False) -> bool:
    print(f"\n{'=' * 60}\n▶ {desc}\n  {' '.join(cmd)}\n{'=' * 60}", flush=True)
    if dry:
        print("  [dry-run] 跳过执行")
        return True
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(PROJ))
    if p.returncode != 0:
        print(f"✗ {desc} 失败（returncode={p.returncode}，{time.time()-t0:.0f}s）", flush=True)
        return False
    print(f"✓ {desc} 完成（{time.time()-t0:.0f}s）", flush=True)
    return True


def main() -> int:
    ap = argparse.ArgumentParser(
        description="搜索短视频榜 → 下载前 N 名短视频 → 统一千川规格 → 上传并打标签")
    ap.add_argument("--keyword", "-k", required=True, help="搜索词，如 亚甲基蓝")
    ap.add_argument("--top", type=int, default=2, help="取前 N 名商品（默认 2）")
    ap.add_argument("--videos", type=int, default=0,
                    help="每个商品最多几条视频（默认 0 = 有多少取多少）")
    ap.add_argument("--no-normalize", action="store_true", help="不统一千川规格")
    ap.add_argument("--no-upload", action="store_true", help="只下载，不上传千川")
    ap.add_argument("--workers", type=int, default=6, help="下载并发（默认 6）")
    ap.add_argument("--jobs", type=int, default=4, help="转码并发（默认 4）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划")
    args = ap.parse_args()

    py = sys.executable
    out_json = DATA / f"搜索_{args.keyword}.json"

    print("搜索式工作流 · 抖音带货短视频 → 巨量千川")
    print(f"  项目目录: {PROJ}")
    print(f"  关键词  : {args.keyword}")
    print(f"  取前    : {args.top} 名商品" + (f"，每个 {args.videos} 条视频" if args.videos else "，每个全部视频"))
    print(f"  千川规格: {'跳过' if args.no_normalize else '统一（原地覆盖，文件名不变）'}")
    print(f"  上传千川: {'跳过' if args.no_upload else '执行（逐商品上传 + 打标签）'}")

    # ① 搜索 + 解析地址
    if not run([py, str(SCRIPTS / "search_rank_videos.py"),
                "--keyword", args.keyword, "--top", str(args.top),
                "--videos", str(args.videos), "--json", str(out_json)],
               f"① 搜索「{args.keyword}」并解析前 {args.top} 名的视频地址", args.dry_run):
        return 1

    if args.dry_run:
        print(f"\n[dry-run] 会下载 {out_json} 里的视频到 {ROOT}")
        return 0

    if not out_json.exists():
        print(f"✗ 没有生成 {out_json}")
        return 1
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    if not payload.get("items"):
        print("✗ 搜索结果为空")
        return 1

    # ② 下载
    if not run([py, str(SCRIPTS / "download_rank_videos.py"),
                "--json", str(out_json), "--out", str(ROOT),
                "--workers", str(args.workers)],
               "② 下载短视频 + 商品主图（每个商品一个文件夹）"):
        return 1

    # ③ 统一千川规格
    if not args.no_normalize:
        if not run([py, str(SCRIPTS / "qianchuan.py"), "--jobs", str(args.jobs)],
                   "③ 统一为巨量千川素材规格"):
            print("⚠ 转码有失败项，上传可能被千川拒收")

    # ④ 上传：只传本次搜索到的商品，逐商品串行（传完一个打标签再下一个）
    if args.no_upload:
        print(f"\n已完成下载。目录：{ROOT}")
        return 0

    dirs = []
    if MANIFEST.exists():
        mf = json.loads(MANIFEST.read_text(encoding="utf-8"))
        dirs = [m["dir"] for m in mf.get("items", []) if m.get("dir")]
    if not dirs:
        print("✗ 读不到本次下载清单，无法确定要传哪些商品")
        return 1

    print(f"\n本次商品文件夹：{', '.join(dirs)}")
    bad = []
    for d in dirs:
        if not run([py, str(SCRIPTS / "qianchuan_upload.py"), "--product", d],
                   f"④ 上传并打标签：{d[:28]}"):
            bad.append(d)

    print(f"\n{'=' * 60}")
    if bad:
        print(f"⚠ {len(bad)} 个商品上传未完成，重跑即可只补缺失：")
        for d in bad:
            print(f"  ✗ {d}")
        print(f"  python scripts\\qianchuan_upload.py --product \"{bad[0]}\"")
        return 1
    print(f"✓ 全部完成：{len(dirs)} 个商品已下载、转码、上传并打好标签")
    print(f"{'=' * 60}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
