#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在短视频榜按关键词搜索 → 取前 N 名商品 → 抓它们的带货短视频直链。

为什么不用晓风插件
------------------
插件是往商品标题的 `<p>` 上写 `videourls` 属性来交付视频地址的。2026-11 实测
这个属性恒为 `"[]"`（插件侧的解析额度/接口不再下发），于是整条下载链路会
静默拿到 0 条视频。本脚本改走页面自身，完全不依赖插件：

1. 榜单每行的 React fiber 上就有完整 `record`：`product_info`（排名/商品名/主图）
   和 `video_list`（每条视频的 `video_ref`、封面、标题、发布时间）；
2. `video_ref` 换真实播放地址，用页面自己的接口
   `POST /compass_api/shop/common/market/entity_by_ref {ref, access_type:1}`，
   返回 `entity.video.play_url` —— 就是可直接下载的 douyinvod mp4 直链。

整个过程只在页面里执行，不点封面、不弹播放器，也不需要插件注入。

用法
----
    python scripts/search_rank_videos.py --keyword 亚甲基蓝 --top 2
    python scripts/search_rank_videos.py --keyword 亚甲基蓝 --top 2 --videos 5
    python scripts/search_rank_videos.py --keyword 亚甲基蓝 --top 2 --json 商品数据/搜索_亚甲基蓝.json

产物：默认 `商品数据/搜索_<关键词>.json`，结构与 `fetch_rank.py` 的输出一致，
可直接喂给 `download_rank_videos.py --json <文件>`。

退出码：0 正常 / 2 没找到榜单页 / 3 搜不到商品 / 4 一条视频地址都没拿到
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROJ = HERE.parent
OUT_DIR = PROJ / "商品数据"
SCRIPTS = HERE

_spec = importlib.util.spec_from_file_location("cvr", HERE / "compass_video_rank.py")
cvr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cvr)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------
# 页面定位与准备
# --------------------------------------------------------------------------
def find_rank_page(sess) -> int:
    """在已打开的标签页里找罗盘榜单页（页面 id 每次都变，不能写死）。"""
    text = sess.call("tabs", {"action": "list"})
    hits = []
    for line in text.split("\n"):
        m = re.match(r"\[(\d+)\]\s+(\S*compass\.jinritemai\.com\S*)", line.strip())
        if m and "rank-product" in m.group(2):
            hits.append(int(m.group(1)))
    return hits[-1] if hits else 0


def ensure_rank_page(sess, auto_open: bool) -> int:
    page = find_rank_page(sess)
    if page:
        return page
    if not auto_open:
        return 0
    log("没有打开的榜单页，先运行 compass_video_rank.py 打开")
    subprocess.run([sys.executable, str(SCRIPTS / "compass_video_rank.py"), "--skip-login"],
                   cwd=str(PROJ))
    time.sleep(2)
    return find_rank_page(sess)


def drop_plugin_overlay(sess, page: int):
    """插件偶尔会弹出全屏「截流」iframe，挡住 tab 与表格，直接摘掉。

    只操作页面 DOM，不涉及插件逻辑；插件没开时什么也不做。
    """
    try:
        out = cvr.js_eval(sess, page, r'''() => {
          const f = document.getElementById("xf_jieliuchouti_if");
          if (!f) return "none";
          f.remove();
          return "removed";
        }''')
        if out.strip('"') == "removed":
            log("已移除插件遮挡的截流 iframe")
    except RuntimeError:
        pass


def ensure_short_tab(sess, page: int):
    """确保停在「短视频榜」tab —— 总榜没有带货短视频列。"""
    if cvr.is_tab_selected(sess, page, "短视频榜"):
        return
    drop_plugin_overlay(sess, page)
    cvr.click_tab(sess, page, "短视频榜")
    time.sleep(4)


# --------------------------------------------------------------------------
# 搜索
# --------------------------------------------------------------------------
SEARCH_JS = r'''() => {
  const vis = e => e.offsetParent !== null;
  const inp = [...document.querySelectorAll("input")].filter(vis)
    .find(i => (i.placeholder || "").includes("可搜索所选条件下的商品名"));
  if (!inp) return "NO_INPUT";
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  setter.call(inp, __KW__);
  inp.dispatchEvent(new Event("input", {bubbles: true}));
  inp.dispatchEvent(new Event("change", {bubbles: true}));
  inp.focus();
  for (const type of ["keydown", "keypress", "keyup"])
    inp.dispatchEvent(new KeyboardEvent(type, {
      key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true
    }));
  return "OK";
}'''

TOTAL_JS = r'''() => {
  const vis = e => e.offsetParent !== null;
  const el = [...document.querySelectorAll("*")].filter(e =>
    vis(e) && e.children.length === 0 && /共\s*\d+\s*条/.test(e.innerText || ""))[0];
  const heads = [...document.querySelectorAll("table thead th")].map(h => (h.innerText || "").trim());
  return JSON.stringify({total: el ? el.innerText.trim() : "", hasVideo: heads.includes("带货短视频")});
}'''

FIRST_ROW_JS = r'''() => {
  const rows = [...document.querySelectorAll("table tbody tr")];
  const r = rows[1];
  return r ? (r.innerText || "").replace(/\s+/g, " ").slice(0, 40) : "";
}'''


def search_keyword(sess, page: int, keyword: str, timeout: int = 45):
    """输入关键词并回车。返回 (命中条数, 首行文本)。条数读不到时返回 -1。"""
    js = SEARCH_JS.replace("__KW__", json.dumps(keyword, ensure_ascii=False))
    if cvr.js_eval(sess, page, js).strip('"') != "OK":
        raise RuntimeError("页面上找不到商品搜索框（页面结构可能变了）")

    deadline = time.time() + timeout
    best = (-1, "")
    while time.time() < deadline:
        time.sleep(2.5)
        try:
            st = json.loads(cvr.js_eval(sess, page, TOTAL_JS))
        except (json.JSONDecodeError, RuntimeError):
            continue
        if not st.get("hasVideo"):
            ensure_short_tab(sess, page)     # 搜索后偶发退回总榜，重新切一次
            continue
        m = re.search(r"共\s*(\d+)\s*条", st.get("total") or "")
        n = int(m.group(1)) if m else -1
        first = cvr.js_eval(sess, page, FIRST_ROW_JS).strip().strip('"')
        if n > 0 and first and first != best[1]:
            best = (n, first)
            # 列表已经换成了新结果，再等一拍让行渲染完
            time.sleep(1.5)
            return best
        if n > 0:
            best = (n, first or best[1])
    return best


# --------------------------------------------------------------------------
# 读商品行 + 解析视频地址
# --------------------------------------------------------------------------
READ_ITEMS_JS = r'''() => {
  const table = document.querySelector("table");
  if (!table) return JSON.stringify({err: "no-table"});
  const rows = [...table.querySelectorAll("tbody tr")].slice(1);   // 第 0 行是表头
  const out = rows.map((r, i) => {
    const key = Object.keys(r).find(k => k.startsWith("__reactFiber$"));
    let f = key ? r[key] : null, rec = null;
    while (f) {
      const mp = f.memoizedProps;
      if (mp && mp.record && mp.record.video_list) { rec = mp.record; break; }
      f = f.return;
    }
    const pi = (rec && rec.product_info) || {};
    const tds = [...r.querySelectorAll("td")];
    const txt = (r.innerText || "").replace(/\s+/g, " ");
    const pm = txt.match(/¥\s*([\d.]+)\s*-\s*¥\s*([\d.]+)/);
    const img = tds[1] ? tds[1].querySelector("img") : null;
    return {
      idx: i,
      rank: (pi.rank || (i + 1)),
      id: String(pi.id || (r.getAttribute("data-row-key") || "").split("_")[0] || ""),
      title: (pi.name || (tds[1] ? (tds[1].innerText || "").split("\n")[0] : "")).trim(),
      pic: pi.image_url || (img ? img.src : ""),
      price: pm ? pm[1] : "",
      price2: pm ? pm[2] : "",
      vcnt: rec ? rec.video_list.length : 0
    };
  });
  return JSON.stringify(out);
}'''

# video_ref → 真实播放地址。接口返回 entity.video.play_url：
#   https://v*.douyinvod.com/...      可直接下载（多数）
#   https://api-play-hl.amemv.com/... 对外 404，只能让页面播放器再解析一次（见 click_fallback）
#   "aigc"                             AIGC 生成，没有直链
RESOLVE_JS = r'''async () => {
  const table = document.querySelector("table");
  const rows = [...table.querySelectorAll("tbody tr")].slice(1);
  const r = rows[__I__];
  if (!r) return JSON.stringify({err: "no-row"});
  const key = Object.keys(r).find(k => k.startsWith("__reactFiber$"));
  let f = key ? r[key] : null, rec = null;
  while (f) {
    const mp = f.memoizedProps;
    if (mp && mp.record && mp.record.video_list) { rec = mp.record; break; }
    f = f.return;
  }
  if (!rec) return JSON.stringify({err: "no-record"});
  const list = rec.video_list.slice(0, __LIMIT__ || rec.video_list.length);
  const rows2 = [];
  let quota = null;
  for (let i = 0; i < list.length; i++) {
    const v = list[i];
    if (!v.video_ref) { rows2.push({i, kind: "fail"}); continue; }
    try {
      const resp = await fetch("/compass_api/shop/common/market/entity_by_ref", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ref: v.video_ref, access_type: 1})
      });
      const j = await resp.json();
      if (typeof j.remaining_cnt === "number") quota = j.remaining_cnt;
      const pu = j && j.entity && j.entity.video ? j.entity.video.play_url : "";
      if (typeof pu === "string" && pu.startsWith("http")) {
        rows2.push({i, kind: pu.includes("api-play") ? "apiplay" : "direct", url: pu});
      } else if (pu === "aigc") {
        rows2.push({i, kind: "aigc"});
      } else {
        rows2.push({i, kind: "fail"});
      }
    } catch (e) { rows2.push({i, kind: "fail"}); }
    // 接口有频控，稍微错开，别把自己限流
    await new Promise(res => setTimeout(res, 120));
  }
  return JSON.stringify({videos: rows2, quota, total: list.length});
}'''


# ---- 兜底：打开「+N」弹层，点第 i 个封面，让播放器解析出可下载地址 ----
POP_OPEN_JS = r'''() => {
  const vis = e => e.offsetParent !== null;
  const pop = [...document.querySelectorAll(".aurora-popover")]
    .filter(e => vis(e) && (e.innerText || "").includes("带货短视频"))[0];
  return pop ? "1" : "0";
}'''

OPEN_MASK_JS = r'''() => {
  const rows = [...document.querySelectorAll("table tbody tr")].slice(1);
  const r = rows[__I__];
  if (!r) return "no-row";
  const td = [...r.querySelectorAll("td")][2];
  const tip = td ? td.querySelector(".moreTip-tAtnXG") : null;
  if (!tip) return "no-mask";
  const b = tip.getBoundingClientRect();
  if (!b.width) return "hidden";
  return JSON.stringify({x: Math.round(b.x + b.width / 2), y: Math.round(b.y + b.height / 2)});
}'''

RECTS_JS = r'''() => {
  const vis = e => e.offsetParent !== null;
  const pop = [...document.querySelectorAll(".aurora-popover")]
    .filter(e => vis(e) && (e.innerText || "").includes("带货短视频"))[0];
  let covers = [];
  if (pop) {
    covers = [...pop.querySelectorAll(".cover-V3KbHV")];
  } else {
    const rows = [...document.querySelectorAll("table tbody tr")].slice(1);
    const r = rows[__I__];
    const td = r ? [...r.querySelectorAll("td")][2] : null;
    covers = td ? [...td.querySelectorAll(".cover-V3KbHV")] : [];
  }
  return JSON.stringify(covers.map(c => {
    const b = c.getBoundingClientRect();
    return {x: Math.round(b.x + b.width / 2), y: Math.round(b.y + b.height / 2)};
  }));
}'''

SRC_JS = r'''() => {
  const v = document.querySelector("video");
  return v ? (v.currentSrc || v.src || "") : "";
}'''

SCROLL_JS = r'''() => {
  const rows = [...document.querySelectorAll("table tbody tr")].slice(1);
  const r = rows[__I__];
  if (!r) return "no-row";
  r.scrollIntoView({block: "center"});
  return "ok";
}'''


def current_src(sess, page: int) -> str:
    try:
        return cvr.js_eval(sess, page, SRC_JS).strip().strip('"')
    except RuntimeError:
        return ""


def open_popover(sess, page: int, idx: int) -> bool:
    """展开「+N」弹层（已经展开就不再点，避免又收起来）。"""
    if cvr.js_eval(sess, page, POP_OPEN_JS).strip('"') == "1":
        return True
    pos = cvr.js_eval(sess, page, OPEN_MASK_JS.replace("__I__", str(idx)))
    try:
        d = json.loads(pos)
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(d, dict) or "x" not in d:
        return False
    sess.call("act", {"page": page, "kind": "click_at",
                      "x": d["x"], "y": d["y"], "diff": "none"})
    time.sleep(1.5)
    return cvr.js_eval(sess, page, POP_OPEN_JS).strip('"') == "1"


def click_fallback(sess, page: int, idx: int, targets: list[int],
                   taken: set[str]) -> dict[int, str]:
    """对拿不到直链的条数，点它的封面让页面播放器解析。

    只有 api-play-hl.amemv.com 这种域名需要走这里：该域名对脚本请求返回 404，
    但页面播放器能正常播放，播放时 `<video>` 的 currentSrc 就是可下载地址。
    """
    got: dict[int, str] = {}
    if not targets:
        return got

    # 播放器一次只放一条，先把当前地址清掉，后面的「换没换源」才好判断
    cvr.js_eval(sess, page, SCROLL_JS.replace("__I__", str(idx)))
    time.sleep(0.8)
    open_popover(sess, page, idx)

    for i in targets:
        rects = json.loads(cvr.js_eval(sess, page, RECTS_JS.replace("__I__", str(idx))))
        if i >= len(rects):
            break
        before = current_src(sess, page)
        r = rects[i]
        sess.call("act", {"page": page, "kind": "click_at",
                          "x": r["x"], "y": r["y"], "diff": "none"})
        src, deadline = "", time.time() + 9
        while time.time() < deadline:
            time.sleep(0.5)
            cur = current_src(sess, page)
            if cur.startswith("http") and cur != before:
                src = cur
                break
        if src and src not in taken:
            taken.add(src)
            got[i] = src
        # 点封面会收起弹层，下一条前重新展开
        open_popover(sess, page, idx)
    return got


def read_items(sess, page: int) -> list[dict]:
    return json.loads(cvr.js_eval(sess, page, READ_ITEMS_JS))


def resolve_videos(sess, page: int, idx: int, limit: int) -> dict:
    js = (RESOLVE_JS.replace("__I__", str(idx))
          .replace("__LIMIT__", str(limit or 0)))
    out = json.loads(cvr.js_eval(sess, page, js))
    if out.get("err"):
        raise RuntimeError(f"读取该商品视频失败：{out['err']}")
    return out


# --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="短视频榜按关键词搜索并抓取前 N 名的视频直链")
    ap.add_argument("--keyword", "-k", required=True, help="搜索词，如 亚甲基蓝")
    ap.add_argument("--top", type=int, default=2, help="取前 N 名商品（默认 2）")
    ap.add_argument("--videos", type=int, default=0,
                    help="每个商品最多取几条视频（默认 0 = 页面给多少取多少，通常 10）")
    ap.add_argument("--json", default="", help="输出文件（默认 商品数据/搜索_<关键词>.json）")
    ap.add_argument("--page", type=int, default=0, help="榜单页 id（默认自动查找）")
    ap.add_argument("--open", action="store_true", help="没有榜单页时自动打开")
    args = ap.parse_args()

    sess = cvr.RobustSession().connect()
    try:
        sess.call("name_session", {"name": "search-rank-videos"})
    except RuntimeError:
        pass

    page = args.page or ensure_rank_page(sess, args.open)
    if not page:
        print("✗ 没找到罗盘榜单页（URL 含 rank-product）")
        print("  先跑：python scripts\\compass_video_rank.py  或加 --open")
        return 2

    ensure_short_tab(sess, page)

    log(f"搜索「{args.keyword}」")
    n, first = search_keyword(sess, page, args.keyword)
    if n <= 0:
        print(f"✗ 搜索「{args.keyword}」没有命中任何商品（或被筛选条件排除）")
        return 3
    log(f"命中 {n} 条，首行：{first[:26]}…")
    log(f"按排名读取前 {min(args.top, n)} 个商品")

    items = read_items(sess, page)
    if not items:
        print("✗ 列表为空，读不到商品行")
        return 3
    # 与 fetch_rank.py 的输出保持同一字段名，下载器可直接复用
    for it in items:
        it["itemid"] = it.pop("id")
    picked = items[:args.top]

    total, aigc_total, skipped, quota = 0, 0, 0, None
    taken: set[str] = set()
    for it in picked:
        log(f"[排名 {it['rank']}] {it['title'][:30]}｜页内视频 {it['vcnt']} 条")
        res = resolve_videos(sess, page, it["idx"], args.videos)
        rows = res.get("videos") or []
        quota = res.get("quota", quota)

        by_idx = {r["i"]: r["url"] for r in rows
                  if r.get("kind") == "direct" and r.get("url")}
        need = [r["i"] for r in rows if r.get("kind") in ("apiplay", "fail")]
        aigc_total += sum(1 for r in rows if r.get("kind") == "aigc")

        if need:
            log(f"  {len(need)} 条没有直接下载地址，改让页面播放器解析")
            extra = click_fallback(sess, page, it["idx"], need, taken)
            by_idx.update(extra)
            skipped += len(need) - len(extra)

        urls = [by_idx[i] for i in sorted(by_idx)]
        it["videos"] = urls
        total += len(urls)
        note = []
        if aigc_total and any(r.get("kind") == "aigc" for r in rows):
            note.append(f"{sum(1 for r in rows if r.get('kind') == 'aigc')} 条为 AIGC（无直链）")
        lost = len(need) - len(extra) if need else 0
        if lost:
            note.append(f"{lost} 条取不到")
        log(f"  取到 {len(urls)} 条直链" + ("（" + "，".join(note) + "）" if note else ""))

    if total == 0:
        print("\n✗ 一条视频地址都没拿到：")
        print("  1) 页面是否还在「短视频榜」（总榜没有带货短视频列）")
        print("  2) 商品行是否被筛选条件过滤掉")
        print("  3) entity_by_ref 是否被限流（返回 st≠0）")
        return 4

    out = Path(args.json) if args.json else OUT_DIR / f"搜索_{args.keyword}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "keyword": args.keyword,
        "count": len(picked),
        "video_count": total,
        "aigc_skipped": aigc_total,
        "source": "search",
        "items": [{**{k: v for k, v in it.items() if k != "idx"}, "videos": it["videos"]}
                  for it in picked],
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n{'=' * 56}")
    for it in picked:
        print(f"  第 {it['rank']} 名  {it['title'][:34]}  {len(it['videos'])} 条")
    print(f"{'=' * 56}")
    if aigc_total:
        print(f"AIGC 视频 {aigc_total} 条没有直链，已跳过")
    if quota is not None:
        print(f"接口剩余额度：{quota}")
    print(f"共 {total} 条视频地址，已保存: {out}")
    print(f"下一步：python scripts\\download_rank_videos.py --json \"{out}\" --workers 6")
    return 0


if __name__ == "__main__":
    sys.exit(main())
