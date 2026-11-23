# -*- coding: utf-8 -*-
"""模拟盘看板 —— 并入主看板（跟「短线看板」「消息看板」一样用网址打开）

v2.9.27（左总 2026-09-21："模拟盘看板为什么打开是浏览器的界面，就不能像短线看板和
消息看板一样的吗？VBS那种"）：
    原来 `模拟盘看板.vbs` 是"先用 python 生成桌面 HTML → 再用浏览器打开本地文件"，
    地址栏是 `file:///C:/Users/...`，跟另两个看板（`http://localhost:8000`）不一致。
    现在加了 `/sim` 这个路由，直接返回 HTML —— 三个看板统一成"网址"形式。

好处：
  · 地址栏是网址（可收藏、可多标签页）
  · 页面自带 30 秒刷新，且每次拿到的都是【服务端现算】的数据（不是磁盘上的旧文件）
  · 不用再往桌面写 HTML 文件

⚠️ 只读：账户状态.json + 实时行情 → 绝不触碰任何交易状态。
"""
import asyncio
import sys
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["模拟盘看板"])

# __file__ = 短线AI/src/展示/api/routes/sim.py
#   parents: [0]=routes [1]=api [2]=展示 [3]=src [4]=短线AI
_ROOT = Path(__file__).resolve().parents[4]
_SIM = _ROOT / "模拟盘"


def _render_sync() -> str:
    """同步送渲染（含拉实时行情，所以放到线程里跑，别阻塞事件循环）"""
    import importlib
    p = str(_SIM)
    if p not in sys.path:
        sys.path.insert(0, p)
    import 看板 as kb
    # 每次 reload：改了 看板.py 不用重启服务也能生效（跟其他模块不同，这里刻意这么做）
    importlib.reload(kb)
    return kb.main(write=False)


@router.get("/sim", response_class=HTMLResponse)
async def sim_dashboard():
    """模拟盘看板页面（只读，不影响交易）"""
    try:
        html = await asyncio.to_thread(_render_sync)
    except Exception as e:                      # 看板挂了也绝不能 500 到没法看
        html = (
            "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<title>模拟盘 · 渲染失败</title></head>"
            "<body style='background:#14161a;color:#e6e8eb;font-family:\"Microsoft YaHei\";padding:40px'>"
            "<h2 style='color:#f5455c'>模拟盘看板渲染失败</h2>"
            f"<pre style='color:#f5455c;white-space:pre-wrap'>{type(e).__name__}: {e}</pre>"
            "<p style='color:#8b93a1'>交易不受影响（看板只是展示）。把这行报错发给 AI 即可排查。</p>"
            "</body></html>"
        )
    return HTMLResponse(content=html)
