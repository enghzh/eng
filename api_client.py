#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一 API 客户端：Lotmi(Ozon Seller API) + Seerfar/LinkFox
- 从同目录 .env.local 读取密钥，读取后不回显完整值
- 用标准库 urllib，不依赖 requests
- 响应落盘到 api_data/，stdout 默认只打印摘要，避免大量数据进上下文

用法：
  python api_client.py check
  python api_client.py lotmi  /v2/product/list '{"filter":{},"last_id":"","limit":10}'
  python api_client.py seerfar --quota                     # 查积分（不消耗）
  python api_client.py seerfar report '{"page":{"pageNumber":1,"pageSize":5}}' [--inline]
  python api_client.py seerfar --preset hot --inline        # 热销榜单预设
  python api_client.py seerfar --preset blue --inline       # 蓝海预设：销量>5000 且价格<500
  可用端点: quota/shop/product/category/report/keyword/mining/backsearch
"""
import os
import sys
import json
import time
import hashlib
import urllib.request
import urllib.error
from pathlib import Path

BASE = Path(__file__).resolve().parent
ENV_FILE = BASE / ".env.local"
OUT_ROOT = BASE / "api_data"

# ---------- .env.local 读取 ----------
def load_env():
    if not ENV_FILE.exists():
        return {}
    out = {}
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if not k:
            continue
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        out[k] = v
    return out

ENV = load_env()

def mask(s):
    if not s:
        return "(未配置)"
    if len(s) <= 8:
        return s[:2] + "***" + s[-2:]
    return s[:4] + "***" + s[-4:] + f" (len={len(s)})"

def need(key):
    v = ENV.get(key, "").strip()
    if not v or "这里填" in v:
        print(f"错误：{key} 未配置。请复制 .env.local.example 为 .env.local 并填入真实值。")
        sys.exit(2)
    return v

# ---------- 通用请求 ----------
def post_json(url, payload, headers, timeout=150):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    h = {"Content-Type": "application/json", "User-Agent": "WorkBuddy-API-Client/1.0"}
    h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return resp.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        return e.code, body
    except Exception as e:
        return 0, json.dumps({"error": str(e)}, ensure_ascii=False)

def save_and_report(tag, status, text, inline=False):
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    fn = OUT_ROOT / f"{tag}-{ts}.json"
    fn.write_text(text, encoding="utf-8")
    print(f"HTTP {status} | 响应已保存：{fn}")
    try:
        obj = json.loads(text)
    except Exception:
        print("非 JSON 响应：" + text[:1000])
        return None
    # 摘要
    if isinstance(obj, dict):
        summ = {}
        for k in ("code", "errcode", "msg", "errmsg", "total", "costToken", "costTime", "result", "error"):
            if k in obj:
                summ[k] = obj[k]
        for k in ("data", "products", "items", "result"):
            if isinstance(obj.get(k), list):
                summ[k + "_count"] = len(obj[k])
        print("摘要：" + json.dumps(summ, ensure_ascii=False))
        if inline:
            print(json.dumps(obj, ensure_ascii=False, indent=2))
    else:
        print(str(obj)[:1000])
    return obj

# ---------- Lotmi / Ozon Seller API ----------
def cmd_lotmi(args):
    if len(args) < 2:
        print("用法：python api_client.py lotmi <路径> '<JSON参数>'")
        sys.exit(2)
    path, payload_s = args[0], args[1]
    if not path.startswith("/"):
        path = "/" + path
    try:
        payload = json.loads(payload_s)
    except Exception as e:
        print(f"JSON 参数解析失败：{e}")
        sys.exit(2)
    cid = need("LOTMI_CLIENT_ID")
    key = need("LOTMI_API_KEY")
    base = ENV.get("LOTMI_API_BASE_URL", "https://api-seller.lotmi.cn").rstrip("/")
    print(f"Lotmi 请求：{base}{path} | Client-Id={mask(cid)} Api-Key={mask(key)}")
    status, text = post_json(base + path, payload, {"Client-Id": cid, "Api-Key": key})
    save_and_report("lotmi", status, text, inline="--inline" in args)

# ---------- Seerfar 官方 Open API ----------
# 官方文档：http://doc.seerfar.cn/api-docs.html?lang=zh-CN
# 鉴权：Authorization: Bearer <platform_api_key>   （必须带 Bearer 前缀）
# Base URL：http://api.seerfar.cn
SEERFAR_PATHS = {
    "quota":        ("GET",  "/open-api/quota"),                       # 查积分，不消耗积分
    "shop":         ("POST", "/open-api/shop/detail/search/ozon"),
    "product":      ("POST", "/open-api/product/detail/search/ozon"),
    "category":     ("POST", "/open-api/category/detail/search/ozon"),
    "report":       ("POST", "/open-api/productReport/search/ozon"),
    "keyword":      ("POST", "/open-api/market/search/ozon"),
    "mining":       ("POST", "/open-api/keyword/mining/ozon"),
    "backsearch":   ("POST", "/open-api/keyword/backSearch/ozon"),
}

PRESETS = {
    "hot":  {"page": {"pageNumber": 1, "pageSize": 20,
                      "orders": [{"field": "sales", "direction": "DESC"}]}},
    "blue": {"page": {"pageNumber": 1, "pageSize": 20,
                      "orders": [{"field": "sales", "direction": "DESC"}]},
             "monthlySales": {"min": 5000}, "price": {"max": 500}},
    "new":  {"page": {"pageNumber": 1, "pageSize": 20,
                      "orders": [{"field": "salesRate", "direction": "DESC"}]},
             "creationDate": 1},
}

def seerfar_key():
    key = (ENV.get("SEERFAR_API_KEY", "").strip()
           or ENV.get("LINKFOX_AGENT_API_KEY", "").strip()
           or ENV.get("LINKFOXAGENT_API_KEY", "").strip())
    if not key or "这里填" in key:
        print("错误：SEERFAR_API_KEY 未配置。")
        sys.exit(2)
    return key

def seerfar_base():
    return ENV.get("SEERFAR_API_BASE_URL", "http://api.seerfar.cn").rstrip("/")

def cmd_seerfar_quota(args):
    key = seerfar_key()
    url = seerfar_base() + "/open-api/quota"
    print(f"Seerfar 查积分：{url} | Key={mask(key)} (不消耗积分)")
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
    }, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, text = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        status, text = 0, json.dumps({"error": str(e)}, ensure_ascii=False)
    save_and_report("seerfar-quota", status, text, inline=True)

def cmd_seerfar(args):
    inline = "--inline" in args
    args = [a for a in args if a != "--inline"]
    if "--quota" in args:
        cmd_seerfar_quota(args)
        return
    # 第一个参数：具名端点 或 自定义路径
    if not args:
        print("用法：python api_client.py seerfar --quota")
        print(" 或： python api_client.py seerfar <端点名> '<JSON参数>' [--inline]")
        print(" 或： python api_client.py seerfar --preset hot|blue|new [--inline]")
        print("可用端点：" + ", ".join(SEERFAR_PATHS))
        sys.exit(2)
    if "--preset" in args:
        i = args.index("--preset")
        name = args[i + 1] if i + 1 < len(args) else "report"
        if name not in PRESETS:
            print("可用预设：" + ", ".join(PRESETS))
            sys.exit(2)
        payload = PRESETS[name]
        method, path = SEERFAR_PATHS["report"]
    elif args[0] in SEERFAR_PATHS:
        method, path = SEERFAR_PATHS[args[0]]
        payload = json.loads(args[1]) if len(args) >= 2 else {}
    else:
        path = args[0] if args[0].startswith("/") else "/" + args[0]
        method = "POST"
        payload = json.loads(args[1]) if len(args) >= 2 else {}
    key = seerfar_key()
    url = seerfar_base() + path
    print(f"Seerfar 请求：{method} {url} | Key={mask(key)}")
    print("提示：该接口按次消耗积分，请确认参数后再调用。")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if method == "POST" else None
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            status, text = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        status, text = 0, json.dumps({"error": str(e)}, ensure_ascii=False)
    save_and_report("seerfar", status, text, inline=inline)

def cmd_check(args):
    print("配置文件：" + str(ENV_FILE))
    print("配置存在：" + ("是" if ENV_FILE.exists() else "否 —— 请复制 .env.local.example 为 .env.local"))
    print()
    print("Lotmi / Ozon Seller API")
    print("  LOTMI_CLIENT_ID      : " + mask(ENV.get("LOTMI_CLIENT_ID", "")))
    print("  LOTMI_API_KEY        : " + mask(ENV.get("LOTMI_API_KEY", "")))
    print("  LOTMI_API_BASE_URL   : " + ENV.get("LOTMI_API_BASE_URL", "https://api-seller.lotmi.cn"))
    print()
    print("Seerfar 官方 Open API")
    skey = (ENV.get("SEERFAR_API_KEY", "").strip()
            or ENV.get("LINKFOX_AGENT_API_KEY", "").strip()
            or ENV.get("LINKFOXAGENT_API_KEY", "").strip())
    print("  SEERFAR_API_KEY      : " + mask(skey))
    print("  SEERFAR_API_BASE_URL : " + ENV.get("SEERFAR_API_BASE_URL", "http://api.seerfar.cn"))
    print("  鉴权方式             : Authorization: Bearer <Key>")
    print()
    ok_l = bool(ENV.get("LOTMI_CLIENT_ID", "").strip()) and bool(ENV.get("LOTMI_API_KEY", "").strip()) and "这里填" not in ENV.get("LOTMI_API_KEY", "")
    ok_s = bool(skey) and "这里填" not in skey
    print("就绪状态：Lotmi=" + ("已配置" if ok_l else "未配置") + " | Seerfar=" + ("已配置" if ok_s else "未配置"))
    print("注意：check 只做本地检查，不发起网络请求、不消耗积分。")

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)
    cmd = sys.argv[1]
    args = sys.argv[2:]
    if cmd == "check":
        cmd_check(args)
    elif cmd == "lotmi":
        cmd_lotmi(args)
    elif cmd == "seerfar":
        cmd_seerfar(args)
    else:
        print("未知命令：" + cmd)
        print(__doc__)
        sys.exit(2)

if __name__ == "__main__":
    main()
