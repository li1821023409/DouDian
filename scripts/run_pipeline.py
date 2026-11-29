#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖音带货短视频 · 全流程流水线

    打开罗盘短视频榜 → 抓榜单直链 → 按商品分文件夹下载（含商品主图）
    → 统一为巨量千川素材规格

⚠️ 千川规格**默认执行**：巨量千川对上传素材有硬性要求（竖版 720x1280 起、
码率 ≥516kbps、4~300s 等），下载到的原始直链经常不达标。这一步是原地
替换，文件名不变，不产生额外文件。确实不需要时加 `--no-qianchuan`。

⛔ 去水印**功能已移除**（2026-11）：本流水线不再提供去水印，也不再接受
任何触发它的参数。传 `--dewatermark` 只会被忽略并提示。原因：一条长视频
要去十几分钟，且会长时间吃满 CPU，与「下载完就上传千川」的实际用途无关。

用法：
    python scripts/run_pipeline.py --top 10                  # 默认：下载 + 统一千川规格
    python scripts/run_pipeline.py --top 10 --no-qianchuan   # 只下载，不转码
    python scripts/run_pipeline.py --top 10 --skip-open      # 页面已打开且在第 1 页时跳过
    python scripts/run_pipeline.py --top 3 --dry-run         # 只打印计划
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

PROJ = Path(r"D:\Data\DouDian")                 # 项目根（硬编码，脚本复制到别处也能跑）
SCRIPTS = PROJ / "scripts"
PY_SYS = r"D:\Install\Python\python.exe"           # 纯标准库脚本用这个


def run(cmd, desc, dry=False):
    print(f"\n{'='*60}\n▶ {desc}\n  {' '.join(cmd)}\n{'='*60}", flush=True)
    if dry:
        print("  [dry-run] 跳过执行")
        return True
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(PROJ))
    el = time.time() - t0
    if p.returncode != 0:
        print(f"✗ {desc} 失败（returncode={p.returncode}，耗时 {el:.0f}s）", flush=True)
        return False
    print(f"✓ {desc} 完成（{el:.0f}s）", flush=True)
    return True


def main():
    ap = argparse.ArgumentParser(description="抖音带货短视频流水线：榜单→下载→统一千川规格")
    ap.add_argument("--from", dest="from_rank", type=int, default=1,
                    help="起始排名（含），从 1 开始。例：--from 10")
    ap.add_argument("--to", dest="to_rank", type=int, default=0,
                    help="结束排名（含）。例：--to 15")
    ap.add_argument("--top", type=int, default=0,
                    help="等价于 --to（只下前 N 名，默认 10）")
    ap.add_argument("--skip-open", action="store_true", help="跳过打开榜单页")
    ap.add_argument("--skip-fetch", action="store_true", help="跳过抓取，复用已有 JSON")
    ap.add_argument("--workers", type=int, default=6, help="下载并发")
    ap.add_argument("--no-qianchuan", action="store_true",
                    help="不统一千川规格（默认会做：巨量千川素材有分辨率等硬性要求）")
    ap.add_argument("--jobs", type=int, default=4, help="千川转码并发（默认 4）")
    ap.add_argument("--clean", action="store_true",
                    help="跑之前先清空 带货短视频 目录（彻底删除，不保留旧产物）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划")
    # ⛔ 去水印已移除。下面几个参数只为兼容旧命令：照收，但不做任何事。
    ap.add_argument("--dewatermark", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--replace", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-clean", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--shards", type=int, default=0, help=argparse.SUPPRESS)
    args = ap.parse_args()

    print("抖音带货短视频流水线")
    print(f"  项目目录: {PROJ}")
    lo = max(1, args.from_rank)
    if args.to_rank:
        hi = args.to_rank
    elif args.top:
        hi = args.top
    elif lo > 1:
        hi = 0            # 只给了起点 → 处理到榜单末尾
    else:
        hi = 10           # 什么都没指定 → 默认前 10
    if hi and hi < lo:
        lo, hi = hi, lo
    span = f"第 {lo}-{hi} 名" if hi else f"第 {lo} 名起（到末尾）"
    print(f"  榜单区间: {span}")
    print("  去水印  : 不执行（功能已移除，本项目不再提供去水印）")
    if getattr(args, "dewatermark", False) or getattr(args, "replace", False):
        print("  ⚠ 收到 --dewatermark/--replace：参数已失效，本次只下载。",
              "要去水印请自行用 video-cleaner 里的原始工具手动处理。")

    # 千川规格是提交素材的硬性要求，所以默认执行；只有显式 --no-qianchuan 才跳过。
    print("  千川规格: " + ("跳过（--no-qianchuan）" if args.no_qianchuan
                            else "执行，原地统一（文件名不变）"))

    # 目录非空时提醒，避免新旧产物混在一起
    out_root = PROJ / "带货短视频"
    if out_root.exists():
        n_exist = len([p for p in out_root.rglob("*.mp4")
                       if not p.name.endswith(".part.mp4")])
        if n_exist:
            if args.clean:
                print(f"  目录清理: 将先删除现有 {n_exist} 个视频及全部子目录")
            else:
                print(f"  ⚠ 目录里已有 {n_exist} 个视频，本次下载会追加进去"
                      f"（要清空请加 --clean）")

    steps = []
    if args.clean:
        steps.append(([PY_SYS, str(SCRIPTS / "clean_output.py"), "--yes"], "⓪ 清空输出目录"))

    # ⓪.5 先把扩展加载好（不碰页面、不刷新）
    # 顺序很关键：必须在「打开页面」之前完成，新开的页面会自动注入；
    # 若放到打开页面之后修复，就不得不刷新页面，而刷新会把榜单 tab
    # 重置回「总榜」，抓取时视频数为 0。
    steps.append(([PY_SYS, str(SCRIPTS / "ensure_extension.py"), "--load"],
                  "⓪.5 确保晓风扩展已加载"))

    if not args.skip_open:
        steps.append(([PY_SYS, str(SCRIPTS / "compass_video_rank.py")], "① 打开罗盘短视频榜页面"))
    if not args.skip_fetch:
        steps.append(([PY_SYS, str(SCRIPTS / "ensure_extension.py"), "--check"],
                      "①.5 验证插件已注入（只检查，不刷新）"))
        steps.append(([PY_SYS, str(SCRIPTS / "fetch_rank.py")],
                      "② 抓取榜单商品与视频直链"))
    steps.append(([PY_SYS, str(SCRIPTS / "download_rank_videos.py"),
                   "--from", str(lo), "--to", str(hi), "--workers", str(args.workers)],
                  f"③ 下载{span}的短视频 + 商品主图（每个商品一个文件夹，文件名=文件夹名_序号）"))

    # ④ 统一千川规格必须放在最后：它要保证最终交付的每一条都合规。
    if not args.no_qianchuan:
        steps.append(([PY_SYS, str(SCRIPTS / "qianchuan.py"), "--jobs", str(args.jobs)],
                      "④ 统一为巨量千川素材规格（原地覆盖，文件名不变）"))

    t0 = time.time()
    for cmd, desc in steps:
        if not run(cmd, desc, dry=args.dry_run):
            return 1

    print(f"\n{'='*60}")
    print(f"流程完成，总耗时 {(time.time()-t0)/60:.1f} 分钟")
    print(f"成品目录: {PROJ / '带货短视频'}")
    # 注意：这里**不要**打印任何去水印命令。
    # 之前这里会输出去水印的后续命令，AI 代理读到后会自动跑去水印，
    # 而用户并没有要求（一条长视频要十几分钟），属于越权执行。
    print(f"{'='*60}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
