@echo off
chcp 65001 >nul
cd /d "C:\Users\44924\Desktop\hello\短线AI"
rem 🔴 v2.10.118：手动抓取在跑（PID 锁）→ 整体跳过，避免两个进程同时抓同花顺
rem   ⚠️ 不用 if exist 判断中文相对路径：cmd 在 UTF-8+chcp 65001 下实测会把
rem      「文件不存在」判成「存在」（2026-10-21 连跑两次都空转），改用 python 判绝对路径
rem   v2.10.131：加 3 小时超时 —— 进程被杀后锁会残留（僵尸锁），旧判断「文件存在就算在跑」会让 bat 永远跳过
"C:\Users\44924\AppData\Local\Programs\Python\Python311\python.exe" -c "import os,sys,json,time;p=os.path.join(r'C:\Users\44924\Desktop\hello\短线AI','\u65e5\u5fd7','.ths_concept.lock');sys.exit(0 if (os.path.exists(p) and 10800 > (time.time()-json.load(open(p)).get('ts',0))) else 1)"
if not errorlevel 1 (
  echo ===== %date% %time% 已有抓取进程在跑，本次整体跳过 ===== >> 日志\ths_cons.log
  exit /b 0
)
echo ===== %date% %time% 开始抓同花顺成分股 ===== >> 日志\ths_cons.log
"C:\Users\44924\AppData\Local\Programs\Python\Python311\python.exe" 工具\抓取_同花顺成分股.py >> 日志\ths_cons.log 2>&1
echo ===== 概念板块成分股（v2.10.108） ===== >> 日志\ths_cons.log
rem  v2.10.129：概念脚本**不重定向**，让进度直接显示在黑窗口里
rem    （原来全写进日志，窗口一片空白，左总以为没跑就关掉了）
"C:/Users/44924/AppData/Local/Programs/Python/Python311/python.exe" 工具\抓取_同花顺概念成分股.py
echo ===== 概念板块结束 ===== >> 日志\ths_cons.log

echo ===== 结束 %date% %time% ===== >> 日志\ths_cons.log
