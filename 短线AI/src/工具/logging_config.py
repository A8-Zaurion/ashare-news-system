"""日志配置 — 写文件，10MB轮换，最多3个文件。

🔴 v2.10.137（2026-10-22 19:30 记）**服务假死根因修复：日志改异步写**。

现场（py-spy dump PID 28048，主线程栈）：
```
emit (logging\\__init__.py:1113)          ← 卡在这里
handle → callHandlers → handle → _log → debug
initialize (jieba\\__init__.py:113)         ← jieba 首次初始化打 debug 日志
get_DAG → __cut_DAG → cut → tokenize (src/工具/text.py:121)
extract_sectors (src/工具/text.py:137) → enrich (src/采集/pipeline/enricher.py:44)
_poll_source (src/调度/orchestrator.py:1383)
```

原来 root 上挂的是 **`RotatingFileHandler`（同步写盘）**：
主线程每写一条日志都要 `stream.write()` + `flush()` 真落盘，**事件循环被文件 IO 拖住**。
本次实测：19:30:39 补全抓完 sina 后，主线程停在 `emit` 里 **13 分钟**没出来，
期间 8000 端口 LISTENING 但**任何接口都超时**（`/news-board/deep-chains`、
`/stats/sector_board_ths`、`/board/summary` 全部 HTTP 000 / 30s），进程 CPU 只有 21s、
内存 241MB ⇒ **不是在算，是在等 IO**。

⇒ 改成 Python 官方推荐的 **`QueueHandler` + `QueueListener`**：
主线程只把 record 丢进内存队列（`SimpleQueue`，无界、不阻塞），
由**后台线程**负责真正写盘。主线程日志耗时从"写盘"降到"入队"（微秒级），
**日志再慢也拖不死看板**。

实测代价：日志落盘延迟约 1 个队列积压周期（毫秒~秒级）；进程被强杀时，
队列里最多丢最后几条日志（可接受，比整个服务假死强得多）。

回滚：把 `root.addHandler(qh)` 换回 `root.addHandler(handler)`、删掉 listener 三行即可。
"""
import atexit
import logging
import logging.handlers
import queue
from pathlib import Path

from src.配置.settings import settings

_LISTENER = None      # 模块级持有，防止被 GC 回收导致后台线程静默退出


def setup_logging() -> None:
    global _LISTENER
    # 幂等：main.py 的 run_once() 和 main() 都调了本函数，重复调用会挂两个
    # QueueHandler + 两个 QueueListener ⇒ 每条日志写两遍、两个线程抢同一个文件句柄。
    if _LISTENER is not None:
        return
    log_dir = Path(settings.LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)

    handler = logging.handlers.RotatingFileHandler(
        str(log_dir / "system.log"),
        maxBytes=10 * 1024 * 1024,  # 10MB
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    ))

    root = logging.getLogger()
    root.setLevel(getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO))

    # v2.10.137：**主线程只入队，后台线程写盘**（原来同步写盘会把事件循环拖死）
    q: queue.SimpleQueue = queue.SimpleQueue()
    qh = logging.handlers.QueueHandler(q)
    root.addHandler(qh)

    listener = logging.handlers.QueueListener(q, handler)
    listener.start()
    _LISTENER = listener
    atexit.register(listener.stop)     # 正常退出时把队列里剩下的日志写完


def get_logger(name: str):
    return logging.getLogger(name)
