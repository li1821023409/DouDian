#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量去水印 —— 已停用（2026-11）

用户明确要求：本项目**不再执行去水印**，功能整体移除。
本文件保留成一个硬性拦截桩，只为了防住两件事：

  1. AI 代理凭旧记忆或旧文档又去跑 `batch_run.py`；
  2. 有人手工敲了这条命令，误启动几小时的全 CPU 负载。

现在跑它会立刻退出，什么都不做。

如果将来确实需要去水印，原始实现还在 git 历史里：
    git log --oneline -- scripts/batch_run.py
    git show <commit>:scripts/batch_run.py > scripts/batch_run.py
也可以直接用独立工具 `video-cleaner/scripts/dewatermark.py`（单条视频）。
"""
import sys

MSG = """
⛔ 去水印功能已移除，本脚本不再执行任何处理。

   原因：本项目现在的流程是「下载 → 统一千川规格 → 上传千川」，
        去水印既不改交付结果，又要几十分钟/条的 CPU 时间。

   确实需要去水印时，用 video-cleaner 里的独立工具手动处理单条视频：
       D:\\Data\\DouDian\\video-cleaner\\.venv\\Scripts\\python.exe ^
         D:\\Data\\DouDian\\video-cleaner\\scripts\\dewatermark.py -i <视频> -o <输出目录>
"""


def main():
    print(MSG)
    return 2


if __name__ == "__main__":
    sys.exit(main())
