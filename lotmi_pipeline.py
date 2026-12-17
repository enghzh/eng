# -*- coding: utf-8 -*-
"""
Lotmi / Ozon 上架流水线脚本
=====================================================================
目标：把「定价 -> 备图 -> 文案 -> 上架 -> 库存」固化为一份配置驱动的流程，
      让每款新品只改一个 JSON 配置，跑一条命令就能得到全部上架输入，
      并把所有已踩过的坑做成校验，减少人工失误。

设计原则（重要）：
  1. 定价器 HTML / Excel 不改（用户明确要求）。定价算法在本脚本里用 Python
     复刻一份，与 HTML 的 solve() 完全一致，只是多算一步「最高价格」。
  2. 「最高价格」= 建议售价 × 1.2（向上取整），用于参加弹性提升活动。
     这是上架表单里的字段，不是改定价器本身。
  3. 作图统一交给「图片制作」任务（工作区 2026-12-08-14-29-04，米拉专家），
     本脚本只做「图片就绪校验 + 3:4 裁切 + 富内容用 JPG 压缩」，不重新作图。
  4. 浏览器上架无法用纯 Python 完成（依赖 WorkBuddy 浏览器接管），因此脚本
     产出机器可读的 listing_plan.json + 人可读的清单，由 AI 按清单逐步执行。
  5. 红线：内容评级 < 65 不允许提交；付费推广不得勾选；库存只填 eng_OGL
     可订购数量 2000，预留库存保持 0，不碰 FBP。
  6. 「填写更多」的字段随类目/产品变化：字段名、数量、控件类型、页面位置都不固定。
     配置只写「要填什么值」，字段在页面上的 node_id/坐标和填写方式由执行时读 DOM
     现场决定；脚本不预设字段清单，不写死坐标，不提供固定填写方式。
  7. **永远用新上架界面**（创建页点「转到」进 /app/products/merged/add），旧
     /app/products/create 不再用：只有新界面能方便地加变体。新界面里图片、标签、
     简介、特征、媒体、富内容都是**按变体独立维护**，切换变体后必须逐项核对，
     不能默认「主商品填过=所有变体都有」。
  8. 多变体富内容：第一个变体用可视化编辑器做完后点「复制 JSON」取格式，
     其余变体直接复用该 JSON 改文案/图片 URL，走富内容弹窗「加载 JSON 代码」
     粘贴。「rich-json」子命令把这一步批量化。
  9. **API 上架（api-publish）俄文化硬规则**（2026-12-10 血坑）：
     - 商品名(4180)、标签(23171)必须纯俄文西里尔；拉丁转写会报
       DESCRIPTION_DECLINE / BR_hashtag_brand / BR_hashtag_marketing。
     - 标签含品牌/营销词会冻结所有属性变更（富内容/颜色样本/必填属性写不进），
       且标签 API 改不动；必须从源头用 import 提交纯俄文名+标签重建。
     - 尺寸/重量是 int32，小数报 invalid value，脚本已 ceil 取整。
     - 图片不得含中文/网址/水印，否则图片审核 4194/4195 拒绝（正式图交米拉）。
     - enrich 已把目标属性强制合并覆盖，避免异步读回覆盖；api_extra_attributes 支持多值 list。

用法（并行工作流，推荐）：
  python lotmi_pipeline.py handoff         <SKU>  # 生成/确认给「图片制作」任务的交接单，标记 images_requested
  python lotmi_pipeline.py prepare-fields  <SKU>  # 只生成字段阶段产物（不依赖图片），我这边可先填字段
  python lotmi_pipeline.py status          <SKU>  # 看当前阶段、缺哪些图、下一步做什么
  python lotmi_pipeline.py prepare-images  <SKU>  # 图到位后裁图 + 生成图片/提交阶段清单（含评级门槛）
  python lotmi_pipeline.py check <SKU> [--stage fields|images|all]  # 分阶段校验，默认 all
  python lotmi_pipeline.py ui-guide               # 新上架界面操作速查（坐标/弹窗/变体坑位）
  python lotmi_pipeline.py upload <SKU>           # 把 ready/*.jpg 复制到无中文上传目录 C:\\lotmi_upload
  python lotmi_pipeline.py rich-json <SKU>        # 按变体批量生成富内容 JSON（首个变体做出模板后复用）
  python lotmi_pipeline.py review <SKU> --notes "本次新坑"  # 上架后复盘（目标单款 ≤10 分钟）

兼容旧命令：
  python lotmi_pipeline.py price <SKU> / prepare <SKU> / list / new / clean --yes
  prepare = prepare-fields + prepare-images（图未到时会明确提示，不阻塞字段阶段）

两轨并行规则：
  轨道A（图片制作任务）：按 handoff 交接单出图，把成品放到 IMAGE_WORKSPACE 根目录。
  轨道B（我，上架任务）：跑 prepare-fields 后先填名称/类目/变体/价格/品牌/标签/简介/特征/最高价格，
                          不提交、不点付费推广；图到位后再跑 prepare-images 补媒体/富内容/评级/提交/库存。

每个产品一个独立文件夹，以产品名(SKU/货号)命名：
  products/<SKU>/
    config.json              该产品全部配置（定价/字段/标签/简介/图片/评级/富内容文案）
    workflow.json            双轨阶段状态（fields_ready / images_ready / submitted_pending_stock ...）
    图片交接单.md             给「图片制作」任务的需求快照
    listing_plan_fields.json 字段阶段机器可读计划
    listing_plan.json        图齐后的完整机器可读计划（含新界面操作参数）
    上架清单_字段.md          先填字段用（不含图片步骤）
    上架清单.md / 上架清单_图片.md  图齐后的完整清单（含上传/媒体/富内容/提交/库存）
    rich_content_<变体SKU>.json       每个变体的富内容 JSON（可直接「加载 JSON 代码」）
    ready/*.jpg              裁成 3:4 的上传图 + 富内容用压缩 JPG

清理范围：失败测试脚本、过程截图、临时配置、缓存、作废的作图原图/中间产物，
全部送回收站可恢复；产品文件夹和三个核心脚本永不清理。
"""

import argparse
import json
import math
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRODUCTS_DIR = ROOT / "products"          # 每个产品一个独立文件夹，以产品名(SKU/货号)命名
# 产品文件夹结构： products/<产品名>/config.json + listing_plan.json + 上架清单.md + ready/

# 图片制作任务的工作区（作图统一在这里做，本脚本只读取）
IMAGE_WORKSPACE = Path(r"D:\素材\workbuddy项目\2026-12-08-14-29-04")

# ------------------------------------------------------------------
# 新上架界面（2026-12-08 验证，唯一入口）
# ------------------------------------------------------------------
LISTING_URL = "https://seller.lotmi.cn/app/products/merged/add?bundleId=28176779"
PRODUCTS_LIST_URL = "https://seller.lotmi.cn/app/products"
# Windows 文件对话框不认中文路径，且不能在「文件名」栏填路径：统一走无中文目录 + Ctrl+L 导航
UPLOAD_TMP_DIR = Path(r"C:\lotmi_upload")
# 富内容 JSON 模板：从 BFJ-1 可视化编辑器点「复制 JSON」取得，作为多变体复用基线
RICH_JSON_TEMPLATE = PRODUCTS_DIR / "BFJ-1暴力风扇" / "rich_content_template.json"

# 操作精度约定（写进清单，避免每次重新踩坑）：
#  - 浏览器 CUA：cua_click 直接用 tab_screenshot 的 2000×971 截图坐标，不要换算。
#  - 系统鼠标（win_helper）：用真实全屏 2560×1440 坐标。ViewImage 会缩放显示，
#    量坐标必须 PIL 裁剪原图再量，绝不能按显示尺寸估算。
#  - DOM node_id 每次渲染都会失效：点击/输入前重新 get_visible_dom，不缓存旧 id。
#  - 点空白失焦要点页面右侧空白处；点左侧会误开「照片编辑器」。

# ------------------------------------------------------------------
# 一、定价算法（与 Lotmi定价器.html 的 solve() 完全一致）
# ------------------------------------------------------------------

# rFBS / Ozon 佣金三档：售价(卢布)区间 -> 费率
TIERS = [
    {"rate": 0.12, "min": 0, "max": 1500, "label": "₽1,500 及以下"},
    {"rate": 0.14, "min": 1500, "max": 5000, "label": "₽1,500.01–5,000"},
    {"rate": 0.15, "min": 5000, "max": math.inf, "label": "₽5,000.01 及以上"},
]


def logistics(ruble, kg, L, W, H):
    """跨境物流费：对应定价表 H 列六档逻辑。
    入参：卢布货值、实重kg、长宽高cm。返回 None 表示超出所有档位。"""
    vol = L * W * H / 12000
    bill = max(kg, vol)
    s = L + W + H
    mx = max(L, W, H)
    if ruble <= 1500:
        if kg <= 0.5 and s <= 90 and mx <= 60:
            return {"fee": kg * 24.2 + 2.8, "ch": "Extra Small", "bill": kg}
        if 0.5 < kg <= 25 and s <= 150 and mx <= 60:
            return {"fee": kg * 16.4 + 22.2, "ch": "Budget", "bill": kg}
        return None
    if ruble <= 7000:
        if kg <= 2 and s <= 150 and mx <= 60:
            return {"fee": kg * 24.2 + 15.5, "ch": "SMALL", "bill": kg}
        if 2 < kg <= 30 and s <= 250 and mx <= 150 and bill <= 31:
            return {"fee": bill * 16.4 + 34.8, "ch": "Premium Small", "bill": bill}
        return None
    if ruble <= 250000:
        if kg <= 5 and s <= 250 and mx <= 150:
            return {"fee": kg * 24.2 + 21.3, "ch": "Big", "bill": kg}
        if 5 < kg <= 30 and s <= 310 and mx <= 150 and bill <= 80:
            return {"fee": bill * 22.2 + 60, "ch": "Premium Big", "bill": bill}
        return None
    return None


def tier_of(ruble):
    for t in TIERS:
        if ruble <= t["max"]:
            return t
    return TIERS[-1]


def price_for_commission(commission, ctx):
    """给定佣金率，迭代求「售价与物流档位」自洽解。
    价外税转嫁口径：P = 固定成本 × 1.22 ÷ (1 − 目标利润率 − 1.22 × 五项费率)"""
    fee_rates = commission + ctx["tail"] + ctx["ads"] + ctx["ret"] + ctx["other"]
    mul = 1.22 if ctx["vat"] else 1
    denom = 1 - ctx["profit"] - mul * fee_rates
    if denom <= 0.001:
        return None
    base = ctx["base"]
    m = max(1, math.ceil(base * mul / denom))
    log = None
    ok = False
    for _ in range(60):
        log = logistics(m * ctx["rate"], ctx["kg"], ctx["L"], ctx["W"], ctx["H"])
        if not log:
            return None
        nm = math.ceil((base + log["fee"]) * mul / denom)
        if nm == m:
            m = nm
            ok = True
            break
        m = nm
    if not ok or m <= 0:
        return None
    return {"m": m, "log": log, "fee_rates": fee_rates, "denom": denom}


def solve_price(p):
    """定价主函数。p 为定价输入字典。返回完整定价结果。"""
    kg = p["weight_g"] / 1000
    ctx = {
        "profit": p["profit"] / 100,
        "tail": p["tail"] / 100,
        "ads": p["ads"] / 100,
        "ret": p["ret"] / 100,
        "other": p["other"] / 100,
        "domestic": p["domestic"],
        "rate": p["rate"],
        "vat": p["vat"],
        "base": p["purchase"] + p["domestic"],
        "kg": kg,
        "L": p["L"], "W": p["W"], "H": p["H"],
    }
    if ctx["rate"] <= 0:
        return {"error": "汇率必须大于 0"}
    if not kg or not ctx["L"] or not ctx["W"] or not ctx["H"]:
        return {"error": "请填写重量和长宽高"}

    candidates = []
    for t in TIERS:
        sol = price_for_commission(t["rate"], ctx)
        if not sol:
            continue
        ruble = sol["m"] * ctx["rate"]
        in_range = (ruble > t["min"] and ruble <= t["max"])
        candidates.append({
            "tier": t, "commission": t["rate"], "price": sol["m"],
            "log": sol["log"], "fee_rates": sol["fee_rates"],
            "ruble": ruble, "in_range": in_range,
        })
    if not candidates:
        return {"error": "三档佣金均无法求出有效售价，请检查重量/尺寸/费率"}
    valid = [c for c in candidates if c["in_range"]]
    pool = valid if valid else candidates
    pick = max(pool, key=lambda c: c["price"])

    m = pick["price"]
    log = pick["log"]
    fee_rates = pick["fee_rates"]
    fixed = ctx["base"] + log["fee"]
    Y = round(m * ctx["rate"] * 22 / 122) if ctx["vat"] else 0
    Z = m * ctx["rate"] - Y
    AA = Z / ctx["rate"]
    AB = AA - fixed - m * fee_rates
    AC = AB / AA if AA > 0 else 0
    status = "可上架" if AC >= 0.15 else ("低利润观察" if AC >= 0 else "亏损需调价")

    return {
        "price": m,                              # 建议售价 ¥
        "ruble": round(m * ctx["rate"]),         # 建议售价 ₽
        "max_price": math.ceil(m * 1.2),         # 最高价格 ¥（弹性提升活动预留 20%）
        "max_price_ruble": math.ceil(m * 1.2 * ctx["rate"]),
        "commission": pick["commission"],
        "tier": pick["tier"]["label"],
        "logistics": log["ch"],
        "log_fee": round(log["fee"], 2),
        "bill_g": round(log["bill"] * 1000),
        "fixed_cost": round(fixed, 2),
        "fee_rates_sum": round(fee_rates * 100, 2),
        "vat_ruble": Y,
        "net_ruble": round(Z),
        "profit": round(AB, 2),
        "margin": round(AC * 100, 2),
        "status": status,
    }


# ------------------------------------------------------------------
# 二、配置读写
# ------------------------------------------------------------------

def product_dir(sku):
    """产品文件夹：products/<产品名>/。

    入参可以是目录名（产品名），也可以是 SKU。目录名与 SKU 不一致时，
    遍历产品目录读 config.json 的 sku 字段匹配，避免每个命令单独打补丁。
    """
    direct = PRODUCTS_DIR / sku
    if direct.exists():
        return direct
    # 目录名 != SKU：按 config.json 的 sku 字段查找
    if PRODUCTS_DIR.exists():
        for d in PRODUCTS_DIR.iterdir():
            if not d.is_dir():
                continue
            cfg_path = d / "config.json"
            if not cfg_path.exists():
                continue
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                if cfg.get("sku") == sku or cfg.get("vendor_code") == sku:
                    return d
            except Exception:
                continue
    return direct


# ------------------------------------------------------------------
# 二·补充：双轨工作流状态（字段轨 / 图片轨）
# ------------------------------------------------------------------

WORKFLOW_STAGES = [
    "config_ready",      # 配置已建
    "priced",            # 定价已算
    "images_requested",  # 已向图片制作任务交接
    "fields_ready",      # 字段阶段产物已生成，可先上架填写
    "images_ready",      # 图片制作任务成品已就绪并裁切
    "content_ready",     # 图片/颜色样本/富内容/评级均达标，可提交
    "submitted",         # 已发送审核（由 AI 执行）
    "submitted_pending_stock",  # 已提交，等后台算出库存后才能填（期间可停止/上新品）
    "stocked",           # 已加 eng_OGL 库存 2000
    "cleaned",           # 流程残留已清理
]


def workflow_path(sku):
    return product_dir(sku) / "workflow.json"


def load_workflow(sku):
    path = workflow_path(sku)
    default = {
        "sku": sku,
        "stage": "config_ready",
        "tracks": {"fields": "pending", "images": "pending"},
        "history": [],
    }
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        default.update(data)
        return default
    except Exception:
        return default


def set_stage(sku, stage, **extra):
    """更新阶段状态并写回 workflow.json（history 追加，不覆盖）。"""
    d = product_dir(sku)
    d.mkdir(parents=True, exist_ok=True)
    wf = load_workflow(sku)
    wf["stage"] = stage
    wf.setdefault("history", []).append({
        "stage": stage,
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(wf.get(k), dict):
            wf[k].update(v)
        else:
            wf[k] = v
    with open(workflow_path(sku), "w", encoding="utf-8") as f:
        json.dump(wf, f, ensure_ascii=False, indent=2)
    return wf


def expected_image_names(cfg):
    """列出作图任务需要交付的文件名（按角色）。"""
    imgs = cfg.get("images", {})
    return [(k, imgs[k]) for k in imgs.get("order", []) if imgs.get(k)]


def missing_images(cfg):
    """返回尚未产出的图片 [(role, filename, absolute_path), ...]。"""
    missing = []
    for role, fn in expected_image_names(cfg):
        p = IMAGE_WORKSPACE / fn
        if not p.exists():
            missing.append((role, fn, str(p)))
    return missing


def load_config(sku):
    d = product_dir(sku)
    path = d / "config.json"
    if not path.exists():
        raise SystemExit("找不到配置：%s\n先运行 python lotmi_pipeline.py new %s 生成模板" % (path, sku))
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    # 目录按产品名命名，SKU 可能不同；记录实际目录名供富内容/清单等路径解析使用
    cfg["_dir"] = d.name
    return cfg


def list_configs():
    if not PRODUCTS_DIR.exists():
        return []
    return sorted(p.name for p in PRODUCTS_DIR.iterdir()
                  if p.is_dir() and (p / "config.json").exists())


TEMPLATE = {
    "sku": "NEW-SKU",
    "name": "俄语商品名称（产品名 + 热搜词 + 长尾词，不要用中文）",
    "vendor_code": "NEW-SKU",
    "category_path": ["汽车用品", "车库和汽车服务用品", "汽车维修抽排设备配件"],
    "pricing": {
        "purchase": 0, "domestic": 0, "weight_g": 0,
        "L": 0, "W": 0, "H": 0,
        "profit": 20, "tail": 2, "ads": 5, "ret": 5, "other": 4,
        "rate": 12.5, "vat": True,
    },
    # 「填写更多」的字段不是定死的：不同类目/产品出现的字段、数量、控件类型都会变。
    # attributes 只描述「要填什么值」和「怎么填的提示」，每个字段可带：
    #   value: 要填的值
    #   type:  input | select（下拉单选）| multiselect（下拉多选）| checkbox | dynamic（现场看）
    #   hint: 填写提示（如"下拉输入编码过滤后选，不要坐标点"），可留空
    # 页面上的 node_id / 坐标不写死，执行时按当时 DOM 现场定位。
    # 下面字段只是示例，按实际页面出现的字段增删改即可。
    "attributes": {
        "危险等级": {"value": "不危险", "type": "select", "hint": "下拉 ArrowDown+Enter 选第一项"},
        "统一计量单位中的商品数量": {"value": "1", "type": "input", "hint": ""},
        "购买倍数": {"value": "1", "type": "input", "hint": ""},
        "型号": {"value": "NEW-SKU", "type": "input", "hint": ""},
        "原产国": {"value": "中国", "type": "select", "hint": "输入中国过滤后选纯中国，避开中国(台湾)/(香港)"},
        "商品颜色": {"value": "红色", "type": "multiselect", "hint": "下拉多选"},
        "保证": {"value": "无担保", "type": "select", "hint": ""},
        "原厂包装数量": {"value": "1", "type": "input", "hint": ""},
        "HS编码": {"value": "8414108900", "type": "select", "hint": "先输入编码过滤再选，不要坐标点"},
        "配套": {"value": "насос, манометр, адаптеры, шланги, аксессуары, кейс", "type": "input", "hint": ""},
        "组合成类似的产品": {"value": "zhen kong beng", "type": "input", "hint": "产品拼音，同类商品合并"},
        "需要标记代码": {"value": False, "type": "checkbox", "hint": "选HS后自动禁用，不勾选"},
    },
    "images": {
        "main": "ozon-main-3x4.png",
        "detail": "ozon-detail-3x4.png",
        "spec": "ozon-spec-3x4.png",
        "color_sample": "ozon-main-3x4.png",
        "rich_image": "ozon-main-3x4.png",
        "order": ["main", "detail", "spec"],
    },
    "tags": [],
    "description": "俄语简介：产品名称 / 用途 / 规格 / 使用场景 / 优势，四段。",
    "rating": {"media": 0, "features": 30, "description": 25},
    # 富内容（多变体必填：第一个变体可视化编辑器做完后复制 JSON，其余复用改文案）：
    #   text_by_variant 的 key 用变体 sku；没写的变体用 description 兜底。
    #   image_role 指定用哪个角色的图（执行时从页面拿 Ozon 上传后的 URL）。
    #   template 留空=用 RICH_JSON_TEMPLATE，也可填产品目录内的 JSON 文件名。
    "rich_content": {
        "image_role": "main",
        "text_by_variant": {},
        "template": "",
    },
}


def get_variants(cfg):
    """返回商品的变体列表。兼容旧配置（无 variants 字段时视为单变体）。

    变体结构（一个商品多个规格/颜色共用一个 Listing）：
      "variants": [
        {"sku":"X-BARE","vendor_code":"X-BARE","option":"без аккумулятора",
         "pricing":{"purchase":10.99,"weight_g":300,...}},   # 只写与商品级不同的项
        ...
      ]
    变体的 pricing 与商品级 pricing 合并（变体优先），这样公共费率只写一次。
    """
    base = cfg.get("pricing", {})
    vs = cfg.get("variants")
    if not vs:
        return [{
            "sku": cfg.get("sku"),
            "vendor_code": cfg.get("vendor_code", cfg.get("sku")),
            "option": "",
            "pricing": dict(base),
        }]
    out = []
    for v in vs:
        p = dict(base)
        p.update(v.get("pricing", {}))
        out.append({
            "sku": v.get("sku") or cfg.get("sku"),
            "vendor_code": v.get("vendor_code") or v.get("sku") or cfg.get("vendor_code"),
            "option": v.get("option", ""),
            "pricing": p,
        })
    return out


def price_all(cfg):
    """对商品的所有变体定价，返回 [(variant, price_result), ...]。"""
    return [(v, solve_price(v["pricing"])) for v in get_variants(cfg)]


def new_config(sku):
    d = product_dir(sku)
    d.mkdir(parents=True, exist_ok=True)
    path = d / "config.json"
    if path.exists():
        raise SystemExit("配置已存在，不覆盖：%s" % path)
    cfg = json.loads(json.dumps(TEMPLATE))  # 深拷贝，避免污染模板
    cfg["sku"] = sku
    cfg["vendor_code"] = sku
    cfg["attributes"]["型号"]["value"] = sku
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print("已创建产品文件夹：%s" % d)
    print("已生成配置模板：%s" % path)
    print("请填写定价输入、俄语名称、30 个标签、简介、图片文件名后再跑 prepare。")


# ------------------------------------------------------------------
# 三、校验（把踩过的坑变成硬检查）
# ------------------------------------------------------------------

def has_chinese(s):
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(s))


def validate(cfg, price_results, stage="all"):
    """返回 (errors, warnings)。stage=fields 只校验不依赖图片的部分；
    stage=images 只校验图片/评级门槛；stage=all 校验全部。"""
    errors, warnings = [], []

    # 标签：必须 30 个，每个 <=30 字符，# 开头，下划线分词
    tags = cfg.get("tags") or []
    if len(tags) != 30:
        errors.append("主题标签数量 = %d，必须正好 30 个" % len(tags))
    for t in tags:
        if len(t) > 30:
            errors.append("标签超 30 字符：%s (%d)" % (t, len(t)))
        if not t.startswith("#"):
            errors.append("标签必须以 # 开头：%s" % t)
        if " " in t:
            errors.append("标签内不能有空格，用下划线：%s" % t)

    # 手填字段不得出现中文（用户明确要求：英文/拼音/数字）
    manual = [
        ("名称", cfg.get("name")),
        ("货号", cfg.get("vendor_code")),
        ("简介", cfg.get("description")),
    ]
    for label, val in manual:
        if val and has_chinese(val):
            errors.append("%s 含中文，必须改成英文/拼音/数字/俄语：%s" % (label, str(val)[:40]))

    # 简介必须 ≤500 字符：2026-12-08 玫瑰灯实测 600 字符只拿 12.5/25，
    # 缩到 436 字符后描述分满分 25/25。这是拿满描述分的硬条件。
    desc = cfg.get("description") or ""
    if len(desc) > 500:
        errors.append("简介 %d 字符 > 500：描述分只能拿 12.5/25，必须压缩到 ≤500 字符" % len(desc))

    # 特征字段不预设清单：逐个按配置判断。
    # 下拉类(select/multiselect)的值是中文平台选项，属正常；手填类(input)不允许中文。
    # 字段可用 allow_cn=true/false 覆盖按 type 的默认判断。
    for k, meta in cfg.get("attributes", {}).items():
        if isinstance(meta, dict):
            val = meta.get("value")
            ftype = meta.get("type", "dynamic")
            if "allow_cn" in meta:
                allow_cn = bool(meta["allow_cn"])
            else:
                allow_cn = ftype in ("select", "multiselect")
        else:
            # 兼容旧格式（纯值字符串）：按手填处理
            val, ftype, allow_cn = meta, "input", False
        if isinstance(val, str) and val and not allow_cn and has_chinese(val):
            errors.append("特征-%s(%s) 含中文，需改成英文/拼音/数字或设 allow_cn=true：%s" %
                          (k, ftype, val[:40]))

    # 定价（逐个变体校验）
    for v, pr in price_results:
        tag = v["sku"]
        if "error" in pr:
            errors.append("[%s] 定价失败：%s" % (tag, pr["error"]))
        else:
            if pr["margin"] < 15:
                warnings.append("[%s] 到手利润率 %.2f%% < 15%%，建议调价" % (tag, pr["margin"]))
            if pr["status"] != "可上架":
                warnings.append("[%s] 定价状态：%s" % (tag, pr["status"]))

    # 内容评级：提交前必须 >= 65（字段阶段只提示，不阻断）
    rating = cfg.get("rating", {})
    total = sum(rating.get(k, 0) for k in ("media", "features", "description"))
    if total < 65:
        if stage == "fields":
            warnings.append("内容评级合计 %s < 65：字段阶段不阻断，图片阶段需补齐到 65" % total)
        else:
            errors.append("内容评级合计 %s < 65，禁止提交（需补齐媒体/颜色样本/富内容）" % total)

    # 图片（字段阶段不检查；由图片制作任务产出，prepare-images 再校验）
    if stage == "fields":
        return errors, warnings

    imgs = cfg.get("images", {})
    order = imgs.get("order", [])
    if len(order) < 3:
        errors.append("商品照片至少 3 张（主图/详情/规格），当前 %d 张" % len(order))
    for key in order:
        fn = imgs.get(key)
        if not fn:
            errors.append("图片顺序里有未定义的文件：%s" % key)
            continue
        # 2026-12-10 修订：图片既可能在图片制作工作区（UI上架流程），
        # 也可能已本地化到产品目录 ready/（API上架流程，图来自图床/米拉成品）。
        # 两处任一存在即通过，避免纯 API 上架被老路径误拦。
        in_workspace = (IMAGE_WORKSPACE / fn).exists()
        cfg_dir = cfg.get("_dir")
        in_ready = bool(cfg_dir and (PRODUCTS_DIR / str(cfg_dir) / "ready" / fn).exists())
        if not in_workspace and not in_ready:
            errors.append("图片不存在：%s\\%s 或 %s/ready/%s（作图请到图片制作任务）" %
                          (IMAGE_WORKSPACE, fn, cfg_dir or "?", fn))

    # 富内容：2026-12-09 实测修订——「产品描述」25 分可由简介单独拿满
    # （简介点 DOM 空 div 容器输入俄语 ≤500 字符即可，无需富内容；厨房毛巾礼盒实测
    #  简介填好后描述 0→25/25，未做富内容）。旧认知「富内容是唯一办法」已作废。
    # 富内容仍对转化/多变体有价值，配置了 template/files/text_by_variant 才强制校验。
    rich = cfg.get("rich_content", {})
    # 老商品（真空泵）富内容已在页面生效，只是没归档 JSON：缺文件只警告。
    # 新商品若配置了 rich_content 的 template/files/text_by_variant，则缺文件视为错误。
    require_rich = bool(rich.get("template") or rich.get("files") or rich.get("text_by_variant"))
    for v, _ in price_results:
        jf = rich_file_for(cfg, v["sku"])
        if not jf.exists():
            if rating.get("description", 0) >= 25:
                msg = ("[%s] 描述分写了 25 但缺富内容 JSON：%s（页面已有富内容可忽略；"
                       "否则跑 rich-json 生成并粘贴）" % (v["sku"], jf.name))
                (errors if require_rich else warnings).append(msg)
            continue
        try:
            with open(jf, "r", encoding="utf-8-sig") as f:
                rj = json.load(f)
            blocks = rj.get("content", [{}])[0].get("blocks", [])
            if not blocks:
                errors.append("[%s] 富内容 JSON 的 blocks 为空" % v["sku"])
                continue
            b = blocks[0]
            img = b.get("img", {})
            for k in ("src", "srcMobile"):
                url = img.get(k)
                if not url or url.startswith("{{"):
                    errors.append("[%s] 富内容缺 %s：需从页面上传后拿 Ozon URL 替换占位符" %
                                  (v["sku"], k))
            items = b.get("text", {}).get("items", [])
            if not items or not items[0].get("content"):
                errors.append("[%s] 富内容缺正文文案（text.items[0].content）" % v["sku"])
        except Exception as e:
            errors.append("[%s] 富内容 JSON 无法解析：%s" % (v["sku"], e))

    return errors, warnings


# ------------------------------------------------------------------
# 四、图片准备（裁 3:4 + 富内容用 JPG 压缩；不重新作图）
# ------------------------------------------------------------------

def prepare_images(cfg, out_dir):
    """把图片制作任务的成品复制/裁切到 output/<SKU>/ready/。
    返回 {role: 就绪文件绝对路径}。"""
    try:
        from PIL import Image
    except ImportError:
        return {}, ["未安装 Pillow，跳过图片准备（pip install pillow）"]

    ready = out_dir / "ready"
    ready.mkdir(parents=True, exist_ok=True)
    imgs = cfg["images"]
    result, notes = {}, []

    for role, fn in imgs.items():
        if role == "order" or not fn:
            continue
        src = IMAGE_WORKSPACE / fn
        if not src.exists():
            notes.append("缺失：%s（图片制作任务未产出）" % src)
            continue
        im = Image.open(src).convert("RGB")
        w, h = im.size
        target_ratio = 3 / 4
        ratio = w / h
        # 居中裁成 3:4（平台要求精确 0.75）
        if abs(ratio - target_ratio) > 0.002:
            if ratio > target_ratio:
                nw = int(round(h * target_ratio))
                left = (w - nw) // 2
                im = im.crop((left, 0, left + nw, h))
            else:
                nh = int(round(w / target_ratio))
                top = (h - nh) // 2
                im = im.crop((0, top, w, top + nh))
            notes.append("%s 已从 %dx%d 裁成 3:4" % (fn, w, h))
        # 裁成 900x1200 统一尺寸
        im = im.resize((900, 1200), Image.LANCZOS)
        dst = ready / (role + ".jpg")
        im.save(dst, quality=88, optimize=True)
        result[role] = str(dst)

        # 富内容专用：小体积 JPG（PNG 大图在富内容编辑器会卡在“正在加载”）
        if role == "rich_image":
            small = ready / "rich_image_small.jpg"
            im.resize((675, 900), Image.LANCZOS).save(small, quality=82, optimize=True)
            result["rich_image_small"] = str(small)
            notes.append("富内容请用 rich_image_small.jpg（小体积，避免加载卡住）")

    return result, notes


# ------------------------------------------------------------------
# 五、生成上架计划与清单
# ------------------------------------------------------------------

def rich_template_path(cfg):
    """富内容 JSON 模板：优先产品目录内自定义，否则用全局基线（BFJ-1 复制 JSON）。"""
    rich = cfg.get("rich_content") or {}
    name = rich.get("template")
    if name:
        return product_dir(cfg.get("_dir") or cfg["sku"]) / name
    return RICH_JSON_TEMPLATE


def rich_text_by_variant(cfg, price_results):
    """返回 {变体SKU: 俄语富内容文案}；没单独配的用商品简介兜底。"""
    rich = cfg.get("rich_content") or {}
    by = rich.get("text_by_variant") or {}
    return {v["sku"]: by.get(v["sku"]) or cfg.get("description", "")
            for v, _ in price_results}


def rich_file_for(cfg, variant_sku):
    """某变体的富内容 JSON 路径。优先配置里的 files 映射（兼容历史命名），
    否则用统一命名 rich_content_<变体SKU>.json。"""
    rich = cfg.get("rich_content") or {}
    name = (rich.get("files") or {}).get(variant_sku) or ("rich_content_%s.json" % variant_sku)
    return product_dir(cfg.get("_dir") or cfg["sku"]) / name


def build_plan(cfg, price_results, ready_images, stage="all"):
    imgs = cfg["images"]
    # 主变体 = 第一个（单变体配置里就是它自己）
    main_v, main_pr = price_results[0]
    variants_out = []
    for v, pr in price_results:
        variants_out.append({
            "sku": v["sku"],
            "vendor_code": v["vendor_code"],
            "option": v["option"],
            "price": pr.get("price"),
            "ruble": pr.get("ruble"),
            "max_price": pr.get("max_price"),
            "max_price_ruble": pr.get("max_price_ruble"),
            "weight_g": v["pricing"]["weight_g"],
            "尺寸mm": "%d×%d×%d" % (v["pricing"]["L"], v["pricing"]["W"], v["pricing"]["H"]),
            "commission": pr.get("commission"),
            "logistics": pr.get("logistics"),
            "margin": pr.get("margin"),
            "status": pr.get("status"),
        })
    plan = {
        "stage": stage,
        "sku": cfg["sku"],
        "vendor_code": main_v["vendor_code"],
        "name": cfg["name"],
        "category_path": cfg["category_path"],
        "pricing": cfg["pricing"],
        "price_result": main_pr,
        "is_multi_variant": len(price_results) > 1,
        "variants": variants_out,
        "listing_fields": {
            "价格": main_pr.get("price"),
            "最高价格": main_pr.get("max_price"),
            "最高价格说明": "售价×1.2，参加弹性提升活动预留；务必填到表单「最高价格」字段",
            "货号": main_v["vendor_code"],
            "重量g": main_v["pricing"]["weight_g"],
            "尺寸mm": "%d×%d×%d" % (main_v["pricing"]["L"], main_v["pricing"]["W"], main_v["pricing"]["H"]),
            "品牌": "无品牌",
            "主题标签": cfg["tags"],
            "简介": cfg["description"],
            "特征": cfg["attributes"],
        },
        "images": {
            "商品照片顺序": [imgs.get(k) for k in imgs.get("order", [])],
            "颜色样本": imgs.get("color_sample"),
            "富内容图片": imgs.get("rich_image"),
            "就绪文件": ready_images,
        },
        "content_rating": cfg.get("rating", {}),
        "ui": {
            "入口": LISTING_URL,
            "入口说明": "创建页点「转到」进入；旧 /app/products/create 不再用，只有这里能方便加变体",
            "变体卡片": "卡片区「+」添加变体；切换变体后图片/标签/简介/特征/媒体/富内容都是各自独立，必须逐个核对",
            "品牌": "点开品牌框，鼠标移到「无品牌」上单击一次即选中（不要键盘绕）",
            "特征": "「特征」区点「显示更多特征」展开再填；点开评级详情看可得分项(尺寸厘米/假日/商品颜色/材质纹理)，假日选「新年」可使 15→30 满",
            "下拉单选": "单选下拉不要用 ArrowDown+Enter 盲选(会把表单误选成七面体)；先点开看选项名，或 type 关键词过滤后点目标项",
            "下拉多选": "多选下拉(原产国/商品颜色)先 type 关键词过滤，再点第一个纯选项(如「中国」避开中国台湾/香港)",
            "简介": "简介富文本编辑器要点 DOM 空 div 容器才聚焦(坐标点外层框无效)；俄语≤500字符填好即拿满描述25分，无需富内容",
            "媒体入口": "「添加其他媒体文件」右侧箭头→下拉菜单含：照片/视频/视频封面/颜色样本/富内容/尺码表",
            "上传目录": str(UPLOAD_TMP_DIR),
            "上传方式": "文件对话框用 win_helper.py typepath 'C:\\lotmi_upload'(Ctrl+L导航)；多选图片用 ctrlclick；双击缩略图上传单张",
            "图片顺序": "多选上传按文件名序(spec 常排第一)，若主图是规格表用系统鼠标 drag 把产品实拍图拖到首位",
            "失焦": "点页面右侧空白处；点左侧会误开「照片编辑器」",
            "富内容": "可选：单变体简介已够25分可跳过；多变体首变体用可视化编辑器→复制 JSON，其余加载 JSON 代码粘贴，手机端+电脑端都要有板块",
            "提交": "付费推广两个复选框坐标点击会误触，提交前必须 DOM 核对 checked=false，并用 DOM node 点「发送进行审核」按钮",
            "坐标": "浏览器 CUA 直接用 tab_screenshot 截图坐标(2000×971)；系统鼠标用真实全屏 2560×1440；量坐标先 PIL 裁剪原图；clip 裁切坐标系与 cua_click 不一致,别用 clip 量点击坐标",
        },
        "rich_content": {
            "模板": str(rich_template_path(cfg)),
            "变体文件": {
                v["sku"]: str(rich_file_for(cfg, v["sku"])) for v, _ in price_results
            },
            "文案": rich_text_by_variant(cfg, price_results),
            "图片角色": (cfg.get("rich_content") or {}).get("image_role", "main"),
        },
        "gates": {
            "提交前内容评级>=65": sum(cfg.get("rating", {}).get(k, 0)
                                  for k in ("media", "features", "description")) >= 65,
            "每个变体都达标且逐项核对": True,
            "描述25分": "简介填好(俄语≤500字符,点DOM空div容器输入)即可拿满,富内容可选(多变体建议做)",
            "富内容齐备(多变体建议)": True,
            "付费推广不得勾选": True,
            "库存时机": "提交后等后台把库存从「正在计算中」变为可编辑，不在详情页硬填",
            "库存仓库": "eng_OGL",
            "库存可订购数量": 2000,
            "库存预留": 0,
            "库存勿碰FBP": True,
        },
    }
    return plan


def write_checklist(cfg, plan, price_results, out_dir, stage="all"):
    pr = price_results[0][1]
    lines = []
    A = lines.append
    label = "" if stage == "all" else "（%s阶段）" % ("字段" if stage == "fields" else "图片")
    A("# %s 上架清单%s" % (cfg["sku"], label))
    A("")
    A("> 由 lotmi_pipeline.py 自动生成。按步骤执行，每步完成后核对。")
    if stage == "fields":
        A("> 当前为字段阶段：图片由「图片制作」任务并行处理，先填不依赖图片的信息，不提交。")
    elif stage == "images":
        A("> 当前为图片阶段：字段应已填完，只做上传 / 媒体 / 评级 / 提交 / 库存。")
    A("")
    if stage in ("all", "images"):
        A("## 10 分钟快速路径（先读这段，再按下方细节执行）")
        A("")
        A("| 时间 | 动作 | 加速要点 |")
        A("|---|---|---|")
        A("| 0–1 min | `upload` 备图；打开新界面建商品 + 加 %d 个变体，填名称/类目/品牌/价格/最高价格/重量/尺寸 | 品牌单击「无品牌」；最高价格已算好直接抄 |" % len(price_results))
        A("| 1–5 min | 逐变体填标签/简介/特征，再传 3 图 + 颜色样本 | 简介点 DOM 空 div 容器输入俄语≤500字符即满描述25分；特征必填「假日」(15→30)；单选下拉别用 ArrowDown+Enter 盲选 |")
        A("| 5–8 min | 富内容（可选，多变体建议）：首变体可视化编辑器，复制 JSON；其余加载 JSON 粘贴 | 单变体简介已够25分可跳过；提交前用 DOM 核对两个推广复选框 checked=false |")
        A("| 8–10 min | 核对每变体评级≥65、付费推广不勾、不碰 FBP，用 DOM 点「发送进行审核」 | 用 DOM node 点按钮/复选框，坐标点击会误触；传图后主图若是规格表用系统鼠标拖产品图到首位 |")
        A("")
        A("> 库存是异步的：等后台从「正在计算中」变为可编辑再填，不计入 10 分钟。")
        A("> 效率铁律：一次 cua_execute 连做 click→type→screenshot 少往返；node_id 每次重读；")
        A("> 上架完立刻跑 `review <SKU> --notes \"本次新坑\"`，能固化就改脚本。")
        A("")
    A("## 0. 定价结果（%d 个变体）" % len(price_results))
    A("")
    if len(price_results) > 1:
        A("| 变体(规格) | 货号 | 建议售价 | 最高价格(×1.2) | 佣金档 | 物流 | 利润率 |")
        A("|---|---|---|---|---|---|---|")
        for v, r in price_results:
            A("| %s | %s | ¥%s (₽%s) | **¥%s** | %s | %s ¥%s | %s%% (%s) |" %
              (v["option"], v["vendor_code"], r.get("price"), r.get("ruble"),
               r.get("max_price"), r.get("tier"), r.get("logistics"), r.get("log_fee"),
               r.get("margin"), r.get("status")))
        A("")
        A("> 一个商品多个变体：共用一个 Listing（名称/类目/图片/标签/简介/特征），")
        A("> 每个变体有自己的货号、售价、最高价格、重量、尺寸。上架时在主商品里「添加变体」。")
    else:
        A("| 项目 | 值 |")
        A("|---|---|")
        A("| 建议售价 | ¥ %s （≈₽ %s） |" % (pr.get("price"), pr.get("ruble")))
        A("| **最高价格** | **¥ %s** （≈₽ %s） ← 填到表单「最高价格」，售价×1.2 |" %
          (pr.get("max_price"), pr.get("max_price_ruble")))
        A("| 佣金档 | %s（%.0f%%） |" % (pr.get("tier"), pr.get("commission", 0) * 100))
        A("| 物流渠道 | %s，费 ¥%s，计费重 %sg |" %
          (pr.get("logistics"), pr.get("log_fee"), pr.get("bill_g")))
        A("| 到手利润率 | %s%%（%s） |" % (pr.get("margin"), pr.get("status")))

    # ---------- 字段轨：不依赖图片，先填 ----------
    if stage in ("all", "fields"):
        A("")
        A("## 1. 进入新上架界面（唯一入口）")
        A("")
        A("- 创建页点「转到」进 `%s`；旧 /app/products/create 不再用（加变体麻烦）。" % LISTING_URL)
        A("- 卡片区「+」添加变体，共 %d 个：%s。" %
          (len(price_results), " / ".join(v["sku"] for v, _ in price_results)))
        A("- **变体独立维护**：图片、标签、简介、特征、媒体、富内容都按变体各自保存。")
        A("  切换变体后逐项核对，不要以为主变体填过其他变体就自动有。")
        A("- 名称：%s" % cfg["name"])
        A("- 类目：%s" % " > ".join(cfg["category_path"]))
        for v, r in price_results:
            A("- 变体「%s」(货号 %s)：售价 ¥%s ／ **最高价格 ¥%s**（×1.2，填表单「最高价格」）"
              " ／ 重量 %sg ／ 尺寸 %s" %
              (v["option"] or v["sku"], v["vendor_code"], r.get("price"), r.get("max_price"),
               v["pricing"]["weight_g"],
               "%d×%d×%d" % (v["pricing"]["L"], v["pricing"]["W"], v["pricing"]["H"])))
        A("")
        A("## 2. 品牌 / 标签 / 简介（每个变体各做一遍）")
        A("")
        A("- 品牌：点开下拉，鼠标移到「无品牌」上**单击一次**即可；不要用 type/ArrowDown/Enter 绕。")
        A("- 主题标签：30 个，**逐个 type + Enter**，整串粘贴会被吞字符；每个 ≤30 字符。")
        A("- 简介：俄语四段；标签浮层挡住简介框时先 Escape 折叠再 Tab 过去。")
        A("")
        A("## 3. 特征（填写更多）—— 字段随类目变化，勿按固定位置填写")
        A("")
        A("- **先点「显示更多特征」展开**，否则特征分拿不满 30/30。")
        A("> 每次出现的字段名、数量、控件类型都不同。**先在页面读 DOM 拿到当前实际字段，")
        A("> 再按下方「要填的值」逐个匹配填入；node_id 与坐标每次都变，不要照抄历史坐标。**")
        A("")
        A("| 字段（按实际页面匹配） | 要填的值 | 控件类型 | 填写提示 |")
        A("|---|---|---|---|")
        for k, meta in cfg["attributes"].items():
            if isinstance(meta, dict):
                val = meta.get("value")
                ftype = meta.get("type", "dynamic")
                hint = meta.get("hint", "")
            else:
                val, ftype, hint = meta, "input", ""
            A("| %s | %s | %s | %s |" % (k, val, ftype, hint or "—"))
        A("")
        A("- 通用填法：输入框 dom_cua_click(node_id) + cua_type；下拉先输入过滤再选，不靠坐标点。")
        A("- 目标：特征评分 30/30。")
        A("- **字段阶段到此为止：不要提交，不要勾付费推广，图片等图片制作任务回传。**")

    # ---------- 图片轨：图到位后做 ----------
    if stage in ("all", "images"):
        A("")
        A("## 4. 图片（每个变体分别传）")
        A("")
        A("- 商品照片顺序：%s" % " → ".join(
            str(plan["images"]["商品照片顺序"][i]) for i in range(len(plan["images"]["商品照片顺序"]))))
        A("- 先跑 `upload` 把 ready/*.jpg 复制到 `%s`（中文路径在文件对话框会被截断）。" % UPLOAD_TMP_DIR)
        A("- 「添加其他媒体文件」→「照片」；**必须系统鼠标点击上传虚线框**才会弹文件对话框：")
        A("  CDP 合成点击（cua_click / dom_cua_click）对原生 file input 无效，点了不会弹窗，"
          "必须用 win_helper.py click 用系统鼠标点真实屏幕坐标（先 shot + PIL 裁剪原图量坐标）。")
        A("  文件对话框 **Ctrl+L 在导航栏输入目录**，双击缩略图；**不要在「文件名」栏填图片路径**。")
        A("  **对话框可能延迟 1–2 秒才出现，点一次后先看截图，别连点**；")
        A("  **上传顺序**：先双击 main.jpg 传主图 → 再点上传框，单击 detail.jpg + ctrlclick spec.jpg")
        A("  + keybd_event 按 Enter 批量传；这样顺序天然正确，无需拖拽。")
        A("- 媒体弹窗完整流程：箭头菜单→照片 →「媒体添加」弹窗 → 上传到「商品照片」→ "
          "**滚到弹窗最底部点「保存」** → 弹出「相册」预览（3 张图）→ 关相册 → "
          "**刷新上架页**评分才更新（媒体 0→13.5）。")
        A("- 上传后**不要点左侧裁剪**；上传圈消失才算完成；重复图悬停点右上角垃圾桶删除。")
        A("- 排序：系统鼠标按住拖拽（HTML5 拖拽无效）。")
        A("- 关浮层/失焦点**页面右侧空白处**；点左侧会误开「照片编辑器」。")
        A("- 颜色样本：箭头菜单→「颜色样本」→「媒体添加」弹窗的「颜色样本」标签→上传→**保存**；")
        A("  弹窗「保存」按钮用 DOM node 点（系统坐标点容易误触上传区再次打开文件对话框）。")
        A("- 评级/分数可能延迟刷新：填完最后一项特征后先做下一件事，再以**下一次截图**为准。")
        A("")
        A("## 5. 富内容（可选：单变体简介已够 25 分；多变体建议做）")
        A("")
        A("- **2026-12-09 实测**：简介填好（俄语≤500字符，点 DOM 空 div 容器输入）即可拿满描述 25 分，")
        A("  单变体产品可跳过富内容。旧版「富内容是描述分唯一办法」已作废。多变体产品为转化仍建议做。")
        A("- 箭头菜单→「富内容」→打开可视化编辑器→空页面「创建」。")
        A("- 左侧板块库拖「右边的图片和文字」到画布：起点板块中心、终点画布中心，")
        A("  用 win_helper 系统鼠标拖（**真实全屏 2560×1440 坐标**；ViewImage 显示图是缩放的，")
        A("  量坐标必须 PIL 裁剪原图再量）。")
        A("- 手机端：上传产品图、删标题「Заголовок」、正文填俄语简介。")
        A("- 电脑端：点左侧面板顶部电脑图标，简介自动同步，只需再传一次图。")
        A("- 两端齐全后点右上角「应用」→按钮变绿→回填 JSON 到弹窗→**再点弹窗「应用」**才真正保存。")
        A("- **多变体加速**：第一个变体做完后点「复制 JSON」拿格式；其余变体在富内容弹窗")
        A("  点「加载 JSON 代码」粘贴改好的 JSON，省去整套拖拽。用 `rich-json` 批量生成：")
        for v, _ in price_results:
            A("  - %s → %s" % (v["sku"], rich_file_for(cfg, v["sku"])))
        A("  JSON 里的 `src`/`srcMobile` 要换成页面上传后拿到的 ozonstatic 链接。")
        A("")
        A("## 6. 提交前红线检查")
        A("")
        A("- [ ] **每个变体**内容评级 ≥ 65（当前媒体 %s + 特征 %s + 描述 %s = %s）" %
          (cfg["rating"].get("media"), cfg["rating"].get("features"),
           cfg["rating"].get("description"),
           sum(cfg["rating"].get(k, 0) for k in ("media", "features", "description"))))
        A("- [ ] 描述分 25 已达标（简介 ≤500 字符即可拿满；富内容非必需）")
        A("- [ ] 三个复选框（需要标记代码/快速收集评价/品牌推广）全部 `checked=false`——")
        A("      **用 visible DOM 读 checked；坐标点击曾误勾「快速收集评价」！**")
        A("- [ ] 不碰 FBP")
        A("")
        A("## 7. 提交（由 AI 执行）")
        A("")
        A("- **用 DOM node 点「发送进行审核」按钮**（坐标点击曾误触推广复选框）；跳回添加商品页即成功。")
        A("")
        A("## 8. 库存（等后台更新后再填）")
        A("")
        A("- 提交后**不进商品详情页**；等列表里该 SKU 的库存从「正在计算中」变为可编辑。")
        A("- 对应 SKU →「在我的仓库里」→ 仓库 eng_OGL → 可订购数量 **2000**；")
        A("  **待备货订单预留库存留空/保持 0**；不要点「在FBP仓库中」。")
        A("- 期间可以停止操作或继续上新产品。")
    A("")
    if stage == "all":
        filename = "上架清单.md"
    elif stage == "fields":
        filename = "上架清单_字段.md"
    else:
        filename = "上架清单_图片.md"
    path = out_dir / filename
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


# ------------------------------------------------------------------
# 六、清理（每个上架流程跑完后执行，把残留丢进回收站，可恢复）
# ------------------------------------------------------------------

# 保留白名单：这些是流程本身依赖的文件，绝不清理
KEEP_FILES = {
    "lotmi_pipeline.py", "win_helper.py", "listing_text.py",
}

# 待清理的残留规则（相对 ROOT 的 glob 模式）
CLEAN_PATTERNS = [
    "_*.png",                # 所有下划线开头的过程截图（shot/crop/定位截图）
    "btn*.png", "addbtn.png", "bigcrop.png", "createbtn.png", "dlg*.png",
    "exitbtn.png", "exitwide.png", "fields.png", "mediabtn*.png",
    "menucrop.png", "savebtn.png", "scan*.png", "scoredlg.png",
    "subbtn.png", "tabs*.png", "tag2area.png", "tag2test2.png",
    "topbtn*.png", "v2colorcrop.png", "v2menu.png", "vcards*.png",
    "upload_dialog*.py",     # 失败/中断的文件对话框测试脚本 v1~v11
    "dialog_diag.py",        # 对话框诊断脚本
    "_dialog_screen*.png",   # 过程截图
    "_dlg_crop.png",
    "tag_actions.json",      # 标签临时动作数据
    "__pycache__",           # 缓存
    "*.pyc",
    # 作图中间产物 / 原图（作图已交给图片制作任务，本项目不再保留）
    "assets", "backgrounds", "cutout", "final", "final_v2", "real_images",
    "make_listing_images.py", "make_listing_images_v2.py",
    "fetch_real_images.py", "download_known_images.py",
    "output",                # 旧的输出目录，已迁到 products/<产品名>/
    "_source_images",        # 1688 下载的原图中间产物（成品素材已交图片制作任务）
]

# 项目外的过程截图目录
TEMP_SCREEN_DIR = Path(r"C:\lotmi_tmp")


def recycle(path):
    """把路径送进回收站（可恢复）。优先用 send2trash，回退到移动到一个备份目录。"""
    p = Path(path)
    if not p.exists():
        return "不存在"
    try:
        from send2trash import send2trash
        send2trash(str(p))
        return "已放入回收站"
    except ImportError:
        pass
    # 回退：移到项目外的回收暂存目录，不直接删除（安全优先）
    trash = ROOT.parent / "_lotmi_trash"
    trash.mkdir(exist_ok=True)
    dst = trash / p.name
    n = 1
    while dst.exists():
        dst = trash / ("%s_%d" % (p.name, n))
        n += 1
    try:
        shutil.move(str(p), str(dst))
        return "已移到 " + str(dst)
    except Exception as e:
        return "清理失败：%s" % e


def cmd_clean(args):
    targets = []
    # 项目目录内
    for pattern in CLEAN_PATTERNS:
        for p in ROOT.glob(pattern):
            if p.name in KEEP_FILES or p == PRODUCTS_DIR:
                continue
            # 产品文件夹里的内容不清理
            if PRODUCTS_DIR in p.parents or p == PRODUCTS_DIR:
                continue
            targets.append(p)
    # 项目外的过程截图目录（整个目录）
    if TEMP_SCREEN_DIR.exists():
        targets.append(TEMP_SCREEN_DIR)

    seen = set()
    targets = [p for p in targets if not (str(p) in seen or seen.add(str(p)))]
    if not targets:
        print("没有需要清理的残留。")
        return

    print("=== 待清理残留（都会送进回收站，可恢复）===")
    for p in targets:
        print("  ", p)
    if not args.yes:
        print("\n这是预览。确认清理请加 --yes：python lotmi_pipeline.py clean --yes")
        return

    ok = 0
    for p in targets:
        r = recycle(p)
        print("  [%s] %s" % (r, p))
        if not r.startswith("清理失败"):
            ok += 1
    print("\n已清理 %d/%d 项。保留：lotmi_pipeline.py / win_helper.py / listing_text.py / products/" % (ok, len(targets)))


# ------------------------------------------------------------------
# 七、命令
# ------------------------------------------------------------------

def write_handoff(sku, cfg):
    """生成给「图片制作」任务的交接单：产品目录一份快照，图片制作工作区一份任务单。
    已存在的工作区交接单不覆盖（避免冲掉已经细化的作图说明）。"""
    d = product_dir(sku)
    d.mkdir(parents=True, exist_ok=True)
    product_file = d / "图片交接单.md"
    workspace_dir = IMAGE_WORKSPACE / (sku + "_素材")
    workspace_file = workspace_dir / "作图交接说明.md"

    lines = []
    A = lines.append
    A("# %s — 作图交接单" % sku)
    A("")
    A("> 由 lotmi_pipeline.py 生成。这是「图片制作」任务与上架任务的交接契约：")
    A("> 图片制作任务只按本单出图；上架任务并行填写不依赖图片的信息；")
    A("> 图回传后只做上传 / 颜色样本 / 富内容 / 评级 / 提交 / 库存。")
    A("")
    A("## 一、商品与规格（外观必须保真，不得重画或改色）")
    A("")
    A("- 俄语商品名：%s" % cfg.get("name", ""))
    A("- 类目：%s" % " > ".join(cfg.get("category_path", [])))
    src1688 = cfg.get("source_1688", "")
    if src1688:
        A("- **1688 原图来源**：%s" % src1688)
        A("  - **用户 2026-12-09 明确要求：把该商品详情页里所有产品相关图片都下载到本素材目录，不能只给几张。**")
        A("  - 必须包含：主图、SKU 各规格图、细节图、使用场景图、**规格/尺寸标注图、功能说明图、配件清单图、包装图**等一切能说明产品功能/用途/规格的图。")
        A("  - 原因：米拉只有看全这些图，才能理解产品怎么用、有什么功能、规格尺寸是多少，才能做出**功能/卖点/用途精准**的图；只给主图会做错。")
        A("  - 图生图时**产品主体严格保真**，不得重画改色；参考图按主体锚/风格锚/细节锚写明角色全部带入。")
    variants = get_variants(cfg)
    if len(variants) > 1:
        A("- **一个商品 + %d 个变体**，共用一个 Listing；作图需覆盖所有规格：" % len(variants))
        for v in variants:
            A("  - %s（货号 %s）" % (v["option"] or v["sku"], v["vendor_code"]))
    else:
        A("- 单商品（货号 %s）" % variants[0]["vendor_code"])
    A("")
    A("## 二、需要产出的图片")
    A("")
    A("- 规格：**3:4 竖版 900×1200**，文案用**俄语**，不要中文方块。")
    A("- **张数 / 画面分工 / 命名由米拉按已确定的做图逻辑自行决定，本单不固定张数、不规定角色。**（用户 2026-12-10 明确：做图逻辑已与米拉说好，不要再固定 5 张。）")
    A("")
    A("下表仅为上架脚本按 config 预期的文件名映射，供回传后整理用，**不构成对米拉出图张数/角色的硬性要求**：")
    A("")
    A("| 角色 | 文件名 | 交付位置 |")
    A("|---|---|---|")
    for role, fn in expected_image_names(cfg):
        A("| %s | `%s` | `%s` 根目录 |" % (role, fn, IMAGE_WORKSPACE))
    A("")
    A("- 颜色样本 / 富内容复用主图，无需另出；富内容小体积 JPG 由上架脚本自动生成。")
    A("")
    A("## 三、作图规范（用户长期要求，必须遵守）")
    A("")
    A("1. 产品占画面约 **1/2**；")
    A("2. 背景符合产品用途（汽修工具→汽车/汽配店；除尘吹风机→电脑桌面/汽车/车间/户外落叶）；")
    A("3. 功能卖点 / 细节 / 配件说明贴合产品用途，用**侧边信息框**补充；")
    A("4. 产品名称放主图**正上方**显眼位置，但**不遮挡产品**；")
    A("5. 不得出现色块、拖影、重影、中文方块等影响美观的 bug；")
    A("6. **产品外观严格保真**：图中产品什么样就什么样，不重新画、不改颜色形状；")
    A("7. 文案俄语，不要中文。")
    A("")
    A("## 四、完成后")
    A("")
    A("图放到 `%s` 根目录后，回上架项目跑：" % IMAGE_WORKSPACE)
    A("")
    A("```")
    A('python lotmi_pipeline.py prepare-images "%s"' % sku)
    A('python lotmi_pipeline.py status "%s"' % sku)
    A("```")
    A("")
    A("然后由 AI 按生成的上架清单补媒体 / 富内容，确认评级 ≥ 65 后提交并加库存。")

    content = "\n".join(lines) + "\n"
    with open(product_file, "w", encoding="utf-8") as f:
        f.write(content)
    created = False
    if not workspace_file.exists():
        workspace_dir.mkdir(parents=True, exist_ok=True)
        with open(workspace_file, "w", encoding="utf-8") as f:
            f.write(content)
        created = True
    return product_file, workspace_file, created


def cmd_handoff(args):
    cfg = load_config(args.sku)
    results = price_all(cfg)
    set_stage(args.sku, "priced")
    product_file, workspace_file, created = write_handoff(args.sku, cfg)
    wf = load_workflow(args.sku)
    tracks = wf.get("tracks", {})
    tracks["images"] = "requested"
    set_stage(args.sku, "images_requested", tracks=tracks,
              handoff=str(product_file), handoff_workspace=str(workspace_file))
    print("=== %s 图片交接完成 ===" % args.sku)
    print("  产品目录交接单 :", product_file)
    print("  图片制作任务单 :", workspace_file, "（%s）" % ("新建" if created else "已存在，沿用不覆盖"))
    print("  当前阶段       : images_requested（图片制作任务接手出图）")
    print("  我这边下一步   : python lotmi_pipeline.py prepare-fields \"%s\"" % args.sku)


def cmd_status(args):
    cfg = load_config(args.sku)
    wf = load_workflow(args.sku)
    print("=== %s 工作流状态 ===" % args.sku)
    print("  当前阶段 :", wf.get("stage"))
    print("  双轨状态 :", wf.get("tracks"))
    missing = missing_images(cfg)
    if missing:
        print("  缺图     :")
        for role, fn, path in missing:
            print("    - [%s] %s  →  %s" % (role, fn, path))
    else:
        print("  缺图     : 无，三张主图均已到位")
    stage = wf.get("stage")
    next_map = {
        "config_ready": "先跑 handoff 交接出图，再跑 prepare-fields 填字段",
        "priced": "跑 handoff 把出图需求交给图片制作任务",
        "images_requested": "图片制作任务出图中；我这边跑 prepare-fields 先填字段，不提交",
        "fields_ready": "字段已就绪，可先在 Ozon 填写；图到后跑 prepare-images",
        "images_ready": "图已到，补媒体/富内容，确认评级 ≥65 后提交",
        "content_ready": "内容达标，执行提交（由 AI 执行），随后加 eng_OGL 库存 2000",
        "submitted": "已发送审核，下一步加库存 eng_OGL=2000，预留 0",
        "submitted_pending_stock": "已提交审核，等后台更新库存可编辑后填 eng_OGL=2000、预留 0；期间可停止或上新产品",
        "stocked": "上架+库存完成，跑 clean --yes 清理残留",
        "cleaned": "流程已结束",
    }
    print("  下一步   :", next_map.get(stage, "未知阶段，请检查 workflow.json"))


def cmd_prepare_fields(args):
    cfg = load_config(args.sku)
    out_dir = product_dir(args.sku)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = price_all(cfg)
    for v, r in results:
        if "error" in r:
            raise SystemExit("[%s] %s" % (v["sku"], r["error"]))

    plan = build_plan(cfg, results, {}, stage="fields")
    with open(out_dir / "listing_plan_fields.json", "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
    checklist = write_checklist(cfg, plan, results, out_dir, stage="fields")

    errors, warnings = validate(cfg, results, stage="fields")
    print("=== %s 字段阶段准备完成（%d 个变体）===" % (args.sku, len(results)))
    for v, r in results:
        print("  [%s] 建议售价 ¥%d / 最高价格 ¥%d（×1.2）" %
              (v["option"] or v["sku"], r["price"], r["max_price"]))
    for w in warnings:
        print("  [提示]", w)
    for e in errors:
        print("  [错误]", e)
    print("产物：")
    print("  ", out_dir / "listing_plan_fields.json")
    print("  ", checklist)
    if errors:
        print("\n字段配置有错误，修正后再填。未标记 fields_ready。")
        sys.exit(1)

    wf = load_workflow(args.sku)
    tracks = wf.get("tracks", {})
    tracks["fields"] = "ready"
    set_stage(args.sku, "fields_ready", tracks=tracks)
    print("\n当前阶段：fields_ready。可以并行先去 Ozon 填字段；不要提交，图片等图片制作任务。")


def cmd_prepare_images(args):
    cfg = load_config(args.sku)
    out_dir = product_dir(args.sku)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = price_all(cfg)
    for v, r in results:
        if "error" in r:
            raise SystemExit("[%s] %s" % (v["sku"], r["error"]))

    missing = missing_images(cfg)
    if missing:
        print("=== %s 图片尚未到位 ===" % args.sku)
        for role, fn, path in missing:
            print("  缺 [%s] %s → %s" % (role, fn, path))
        print("\n图片制作任务仍在出图。字段阶段不受影响，可先跑 prepare-fields 并填写字段。")
        sys.exit(2)

    ready, notes = prepare_images(cfg, out_dir)
    plan = build_plan(cfg, results, ready, stage="all")
    with open(out_dir / "listing_plan.json", "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
    image_checklist = write_checklist(cfg, plan, results, out_dir, stage="images")
    full_checklist = write_checklist(cfg, plan, results, out_dir, stage="all")

    errors, warnings = validate(cfg, results, stage="images")
    print("=== %s 图片阶段准备完成（%d 个变体）===" % (args.sku, len(results)))
    for n in notes:
        print("  [图片]", n)
    for w in warnings:
        print("  [警告]", w)
    for e in errors:
        print("  [错误]", e)
    print("产物：")
    print("  ", out_dir / "listing_plan.json")
    print("  ", image_checklist)
    print("  ", full_checklist)
    print("  ", out_dir / "ready")

    wf = load_workflow(args.sku)
    tracks = wf.get("tracks", {})
    tracks["images"] = "ready"
    if errors:
        set_stage(args.sku, "images_ready", tracks=tracks)
        print("\n当前阶段：images_ready。图已到但有门槛未过（见错误），补齐后再提交。")
        sys.exit(1)
    set_stage(args.sku, "content_ready", tracks=tracks)
    print("\n当前阶段：content_ready。评级达标，可执行提交（由 AI 执行），随后加 eng_OGL 库存 2000。")


def cmd_list(args):
    skus = list_configs()
    print("已有商品配置：")
    for s in skus:
        print("  -", s)
    if not skus:
        print("  （无）")


def cmd_new(args):
    new_config(args.sku)


def cmd_price(args):
    cfg = load_config(args.sku)
    results = price_all(cfg)
    print("SKU:", cfg["sku"], "(%d 个变体)" % len(results))
    for v, r in results:
        if "error" in r:
            raise SystemExit("[%s] %s" % (v["sku"], r["error"]))
        print("\n--- 变体：%s (货号 %s) ---" % (v["option"] or v["sku"], v["vendor_code"]))
        print("建议售价 : ¥ %d  (₽ %d)" % (r["price"], r["ruble"]))
        print("最高价格 : ¥ %d  (₽ %d)  ← 售价×1.2，弹性提升活动预留" %
              (r["max_price"], r["max_price_ruble"]))
        print("佣金档   : %s  (%.0f%%)" % (r["tier"], r["commission"] * 100))
        print("物流     : %s, ¥%.2f, 计费重 %dg" %
              (r["logistics"], r["log_fee"], r["bill_g"]))
        print("到手利润 : ¥%.2f, %.2f%%, %s" % (r["profit"], r["margin"], r["status"]))


def cmd_check(args):
    cfg = load_config(args.sku)
    results = price_all(cfg)
    stage = getattr(args, "stage", "all")
    errors, warnings = validate(cfg, results, stage=stage)
    print("=== %s 校验（%s阶段）===" % (args.sku, stage))
    for w in warnings:
        print("  [警告]", w)
    for e in errors:
        print("  [错误]", e)
    if not errors:
        print("  通过：可以上架（评级 %s，标签 %d 个）" %
              (sum(cfg["rating"].get(k, 0) for k in ("media", "features", "description")),
               len(cfg.get("tags") or [])))
    if errors:
        sys.exit(1)


def cmd_upload(args):
    """把 ready/*.jpg 复制到无中文上传目录，供 Windows 文件对话框双击选择。"""
    load_config(args.sku)  # 只校验 SKU 是否存在
    src = product_dir(args.sku) / "ready"
    if not src.exists():
        raise SystemExit("找不到 ready 目录：%s（先跑 prepare-images）" % src)
    UPLOAD_TMP_DIR.mkdir(parents=True, exist_ok=True)
    copied = []
    for p in sorted(src.glob("*.jpg")):
        shutil.copy2(p, UPLOAD_TMP_DIR / p.name)
        copied.append(p.name)
    print("已复制 %d 张图到 %s" % (len(copied), UPLOAD_TMP_DIR))
    for name in copied:
        print("   ", name)
    print("\n文件对话框操作：Ctrl+L 在导航栏输入 %s，回车，再双击缩略图。" % UPLOAD_TMP_DIR)


def cmd_rich_json(args):
    """按变体批量生成富内容 JSON：复用模板 + 每变体文案 + 可选图片 URL。"""
    cfg = load_config(args.sku)
    tpl_path = Path(args.template) if args.template else rich_template_path(cfg)
    if not tpl_path.exists():
        raise SystemExit("富内容模板不存在：%s\n请先在第一个变体用可视化编辑器做一份富内容，"
                         "点「复制 JSON」保存后重试。" % tpl_path)
    with open(tpl_path, "r", encoding="utf-8-sig") as f:
        tpl = json.load(f)
    blocks = (tpl.get("content") or [{}])[0].get("blocks", [])
    if not blocks:
        raise SystemExit("模板里没有 blocks：%s" % tpl_path)

    results = price_all(cfg)
    texts = rich_text_by_variant(cfg, results)
    out_dir = product_dir(args.sku)
    out_dir.mkdir(parents=True, exist_ok=True)
    for v, _ in results:
        d = json.loads(json.dumps(tpl, ensure_ascii=False))  # 深拷贝，避免变体间互相污染
        b = d["content"][0]["blocks"][0]
        items = b.get("text", {}).get("items", [])
        content = texts.get(v["sku"]) or cfg.get("description", "")
        if items:
            items[0]["content"] = content
        else:
            b.setdefault("text", {})["items"] = [{"type": "text", "content": content}]
        if args.url:
            b.setdefault("img", {})["src"] = args.url
            b.setdefault("img", {})["srcMobile"] = args.url
        out = rich_file_for(cfg, v["sku"])
        with open(out, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        print("[%s] 已生成 %s" % (v["sku"], out.name))

    if not args.url:
        print("\n提示：JSON 里的 src/srcMobile 仍是模板 URL。执行时从页面上传后拿到")
        print("ozonstatic 链接，替换后粘到富内容弹窗的「加载 JSON 代码」。")
        print("若已拿到链接：rich-json <SKU> --url \"<ozonstatic URL>\"")


def cmd_ui_guide(args):
    """打印新上架界面操作速查（不依赖具体产品配置）。"""
    print("=== 新上架界面操作速查（2026-12-09 修订）===")
    print("入口      :", LISTING_URL)
    print("          创建页点「转到」进入；旧 /app/products/create 不再用")
    print("变体      : 卡片区「+」添加；图片/标签/简介/特征/媒体/富内容均按变体独立保存")
    print("品牌      : 点开下拉，鼠标移到「无品牌」单击一次（不要键盘绕）")
    print("特征      : 点「显示更多特征」展开；点开评级详情看可得分项(尺寸厘米/假日/商品颜色/材质纹理)，")
    print("          假日选「新年」可使特征 15→30 满；单选下拉别用 ArrowDown+Enter 盲选(会误选第一项)")
    print("下拉多选  : 原产国/商品颜色先 type 关键词过滤，再点第一个纯选项(中国避开台湾/香港)")
    print("简介      : 富文本编辑器要点 DOM 空 div 容器才聚焦(坐标点外层无效)；俄语≤500字符填好即满描述25分")
    print("媒体入口  : 「添加其他媒体文件」右侧箭头 → 照片/视频/视频封面/颜色样本/富内容/尺码表")
    print("上传触发  : **原生 file input 只能系统鼠标点**：CDP 的 cua_click/dom_cua_click 点上传虚线框")
    print("          不会弹文件对话框(安全限制)，必须 win_helper.py click 点真实屏幕坐标；")
    print("          点完对话框可能延迟 1–2 秒才出现，先等下一次截图，别连点")
    print("上传      : win_helper.py typepath 导航(Ctrl+L)到 %s，双击缩略图；" % UPLOAD_TMP_DIR)
    print("          不要在「文件名」栏填路径；中文路径会被截断")
    print("上传顺序  : 先单张双击 main.jpg 当主图 → 再点上传框，单击 detail.jpg +")
    print("          ctrlclick spec.jpg + keybd_event 按 Enter 批量传；这样顺序天然正确，无需拖拽")
    print("媒体弹窗  : 箭头→照片→上传到「商品照片」→滚到弹窗**最底部点保存**→相册预览→关相册；")
    print("          系统视图与 CDP 视图进度可能不同步，**刷新上架页**评分才从媒体 0→13.5")
    print("颜色样本  : 箭头菜单→「颜色样本」→「媒体添加」弹窗的「颜色样本」标签→上传→保存；")
    print("          上传虚线框蓝色「选择本地文件」链接必须 PIL 裁剪原图量坐标再系统鼠标点")
    print("          (ViewImage 显示图是缩放的，按显示坐标点会点空)；弹窗「保存」优先 DOM node 点，")
    print("          若 CUA 未认领标签则系统鼠标点原图量好的保存坐标也行(避开上传区即可)")
    print("评级延迟  : 填完最后一项特征后分数可能延迟刷新，以**下一次截图**为准；")
    print("          达标组合：媒体 13.5 + 特征 30 + 描述 25 = 68.5")
    print("图片顺序  : 多选按文件名序(spec 常排第一)，若主图是规格表用系统鼠标 drag 把产品实拍图拖到首位")
    print("失焦      : 点页面右侧空白处；点左侧会误开「照片编辑器」")
    print("富内容    : 可选！单变体简介已够描述25分可跳过；多变体首变体可视化编辑器(手机端+电脑端)")
    print("          →「应用」变绿→弹窗再「应用」；其余变体点「复制 JSON」改文案后「加载 JSON 代码」粘贴")
    print("坐标      : 浏览器 CUA 用 tab_screenshot 截图坐标(2000×971)，不要换算")
    print("          系统鼠标 win_helper 用真实全屏 2560×1440；量坐标先 PIL 裁剪原图")
    print("          clip 裁切坐标系与 cua_click 不一致，别用 clip 量点击坐标")
    print("DOM       : node_id 每次渲染都失效，操作前重新读取，不缓存")
    print("评级      : 提交前每个变体 ≥65；描述 25 分简介填好即可(无需富内容)")
    print("提交      : 用 visible DOM 核对三个 checkbox：「需要标记代码」/「快速收集评价」/")
    print("          「品牌推广」全部 checked=false；坐标点击曾误勾「快速收集评价」！")
    print("          然后用 DOM node 点「发送进行审核」，不碰 FBP，由 AI 执行")
    print("库存      : 提交后等后台从「正在计算中」变为可编辑 → 在我的仓库里 → eng_OGL → 2000，")
    print("          待备货预留 0，期间可停止或上新产品")
    print("")
    print("10分钟路径: 0–1 建商品+变体+公共字段 → 1–5 逐变体标签/简介(点DOM空div)/特征(假日必填)+图+颜色样本")
    print("            → 5–8 富内容可选(多变体才做) → 8–10 DOM核对推广复选框+点发送审核")
    print("            → 库存异步后补，不计入 10 分钟")
    print("收尾      : 每次上架完跑 review <SKU> --notes \"本次新坑\"，能固化就改脚本")


def cmd_review(args):
    """上架后记录复盘：耗时 / 新坑 / 固化点，追加到产品目录的 复盘.md。"""
    load_config(args.sku)
    path = product_dir(args.sku) / "复盘.md"
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stage = load_workflow(args.sku).get("stage", "-")
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            body = f.read().rstrip()
    else:
        body = ("# %s 上架复盘\n\n> 每次上架后必填。目标：单款 ≤10 分钟；"
                "经验能固化就立刻改脚本。\n" % args.sku)
    notes = args.notes or "（待填）"
    note_lines = "\n".join("  " + line for line in notes.splitlines())
    entry = ("\n## %s（阶段 %s）\n\n- 本次耗时：%s 分钟\n- 本次新坑 / 新发现：\n%s\n"
             "- 已固化到脚本：%s\n- 下次优化目标：%s\n" %
             (now, stage, args.minutes or "（待填）", note_lines,
              args.scripted or "（待确认：清单 / ui-guide / 校验 / 新命令）",
              args.next or "（待填）"))
    with open(path, "w", encoding="utf-8") as f:
        f.write(body + "\n" + entry)
    print("复盘已写入：%s" % path)
    print("提醒：能固化的经验请立刻改 lotmi_pipeline.py（清单 / ui-guide / 校验 / 新命令），")
    print("      不要只留在复盘里。目标：单款上架 ≤10 分钟。")


def cmd_prepare(args):
    """兼容旧命令：先做字段阶段；图齐则继续图片阶段，图未齐则只保留字段产物。"""
    cmd_prepare_fields(args)
    cfg = load_config(args.sku)
    if missing_images(cfg):
        print("\n[prepare] 图片尚未到位：字段阶段产物已生成，可先填字段；")
        print('[prepare] 图回传后跑 python lotmi_pipeline.py prepare-images "%s" 完成汇合。' % args.sku)
        return
    cmd_prepare_images(args)


# ---------- Ozon CDN 图片图库 ----------
# 背景（2026-12-09 实测确定）：Seller API 无本地图片上传端点；但 Ozon 自有 CDN 图片
# (https://ir-*.ozonstatic.cn/...) 免鉴权公网直链，Ozon 服务器必能抓到，且能跨商品复用。
# 用法：UI 把某 SKU 的图上传一次到 Ozon（转存到 CDN），把链接 add 进图库；
# 之后 api-publish 自动从图库取图，实现纯 API 一键上架。
CDN_CACHE_FILE = ROOT / "cdn_cache.json"

def _cdn_cache_load():
    if CDN_CACHE_FILE.exists():
        try:
            return json.loads(CDN_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}

def _cdn_cache_save(data):
    CDN_CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def _cdn_cache_get(sku):
    return _cdn_cache_load().get(sku, [])

def cmd_cdn_cache(args):
    data = _cdn_cache_load()
    action = args.action
    if action == "add":
        urls = [u.strip() for u in args.urls if u.strip()]
        # 校验：2026-12-10 实测修订——Ozon import 会原样保存任意 HTTP 200 的公网
        # 图片 URL，并不要求一定是 ozonstatic 域名。因此放宽为「任何免鉴权可直链的
        # http(s) 图片 URL」，只要无 cookie 直连返回 200 即可（pomf.lain.la 图床已验证）。
        import subprocess as _sp
        good = []
        for u in urls:
            if not u.lower().startswith(("http://", "https://")):
                print("  [跳过] 非 http(s) 链接：%s" % u)
                continue
            r = _sp.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                         "--max-time", "20", "--noproxy", "*", u],
                        capture_output=True, text=True)
            code = (r.stdout or "").strip()
            if code == "200":
                good.append(u)
                print("  [OK 200] %s" % u)
            else:
                print("  [跳过 HTTP %s] %s" % (code, u))
        if not good:
            print("[cdn-cache] 没有可用链接，未写入图库。")
            return
        cur = data.get(args.sku, [])
        for u in good:
            if u not in cur:
                cur.append(u)
        data[args.sku] = cur
        _cdn_cache_save(data)
        print("[cdn-cache] %s 图库现有 %d 张：%s" % (args.sku, len(cur), str(CDN_CACHE_FILE)))
    elif action == "get":
        urls = data.get(args.sku, [])
        print("[cdn-cache] %s: %d 张" % (args.sku, len(urls)))
        for i, u in enumerate(urls):
            print("  %d. %s" % (i + 1, u))
    elif action == "list":
        if not data:
            print("[cdn-cache] 图库为空。")
        for sku, urls in data.items():
            print("%-24s %d 张" % (sku, len(urls)))
    elif action == "remove":
        if args.sku in data:
            del data[args.sku]
            _cdn_cache_save(data)
            print("[cdn-cache] 已删除 %s" % args.sku)
        else:
            print("[cdn-cache] %s 不在图库中" % args.sku)

def cmd_enrich(args):
    """完善已上架商品的内容评级：补全特征属性 + 富内容(11254) + 颜色样本(color_image)。

    评级构成：媒体 45 + 特征 30 + 描述 25。特征/描述靠属性填满，媒体靠图片+颜色样本+视频封面。
    实测（SHARK-TOOTH 2026-12-10）：55分 → 77.5分（特征30/30、描述25/25、媒体22.5/45）。
    流程：
      1) /v1/product/attributes/update 提交 config.api_extra_attributes + 自动生成的富内容JSON(11254)
      2) /v3/product/info/list 读回当前价格/货币/图片（价格原样带回，绝不覆盖用户手填价）
      3) /v3/product/import 完整回填 + color_image（取自 config.images.color_sample 或图库第2张）
    注意：API 域名 api-seller.lotmi.cn + --noproxy '*'；图床需可免鉴权直连（pomf），
          若图床不可用（未开代理）应提示用户，不要反复试探。
    """
    import subprocess
    cfg = load_config(args.sku)
    d = product_dir(cfg.get("_dir") or cfg["sku"])
    env = {}
    ef = ROOT.parent / ".env.local"
    for raw in ef.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("'\"")
    cid, key = env["LOTMI_CLIENT_ID"], env["LOTMI_API_KEY"]
    api_base = env.get("LOTMI_API_BASE_URL", "https://api-seller.lotmi.cn").rstrip("/")
    if "ozon.ru" in api_base:
        api_base = "https://api-seller.lotmi.cn"

    def api(ep, payload, timeout=120):
        tmp = Path(os.environ.get("TEMP", "/tmp")) / "enrich_payload.json"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cmd = ["curl", "-s", "--max-time", str(timeout), "--noproxy", "*", "-X", "POST",
               api_base + ep, "-H", "Client-Id: " + cid, "-H", "Api-Key: " + key,
               "-H", "Content-Type: application/json", "--data-binary", "@" + str(tmp)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return (r.stdout or "").strip()

    # 图库链接
    urls = {}
    uf = d / "pomf_urls.txt"
    if uf.exists():
        for line in uf.read_text(encoding="utf-8").splitlines():
            if "|" in line:
                k, v = line.split("|", 1)
                urls[k.strip()] = v.strip()
    img_list = list(urls.values())
    main_url = urls.get("main", img_list[0] if img_list else "")
    use_url = urls.get("use", img_list[-1] if img_list else main_url)
    spec_url = urls.get("spec", main_url)

    # 图床可用性预检（失败则提示用户开代理）
    if main_url:
        chk = subprocess.run(["curl", "-s", "-o", os.devnull, "-w", "%{http_code}", "--max-time", "20",
                              "--noproxy", "*", main_url], capture_output=True, text=True)
        if (chk.stdout or "").strip() != "200":
            print("[enrich] ⚠️ 图床不可直连访问（HTTP %s）。请先确认已开代理/图床可达，再重试。不反复试探。"
                  % (chk.stdout or "").strip())
            return

    # 富内容（用 config.description，俄文，参考模板 chess/raShowcase）
    desc = cfg.get("description", "")
    rich = {"content": [{"widgetName": "raShowcase", "type": "chess", "blocks": [
        {"img": {"src": u, "srcMobile": u, "alt": "", "position": "to_the_edge",
                 "positionMobile": "to_the_edge", "widthMobile": 900, "heightMobile": 1200},
         "imgLink": "", "title": {"items": [], "size": "size4", "align": "left", "color": "color1"},
         "text": {"size": "size2", "align": "left", "color": "color1",
                  "items": [{"type": "text", "content": t}]}, "reverse": (i % 2 == 0)}
        for i, (u, t) in enumerate([(main_url, desc), (use_url, desc), (spec_url, desc)])
    ]}], "version": 0.3}
    (d / ("rich_content_%s.json" % args.sku)).write_text(
        json.dumps(rich, ensure_ascii=False, indent=2), encoding="utf-8")
    rich_str = json.dumps(rich, ensure_ascii=False, separators=(",", ":"))

    # 属性：config.api_extra_attributes（字典 id->{value,dictionary_value_id}）+ 富内容
    attrs = []
    extra = cfg.get("api_extra_attributes", {}) or {}
    for aid, spec in extra.items():
        # value/dictionary_value_id 可以是单值，也可以是列表（多选属性）
        specs = spec if isinstance(spec, list) else [spec]
        vals = []
        for sp in specs:
            nv = {"value": sp["value"]}
            if sp.get("dictionary_value_id"):
                nv["dictionary_value_id"] = sp["dictionary_value_id"]
            vals.append(nv)
        attrs.append({"id": int(aid), "complex_id": 0, "values": vals})
    attrs.append({"id": 11254, "complex_id": 0, "values": [{"value": rich_str}]})
    print("[enrich] 提交 %d 个属性（含富内容11254）..." % len(attrs))
    out = api("/v1/product/attributes/update", {"items": [{"offer_id": args.sku, "attributes": attrs}]})
    print("  ", out[:200])

    # 读回价格/货币/图片
    info_out = api("/v3/product/info/list", {"offer_id": [args.sku], "product_id": [], "sku": [],
                   "filter": {"offer_id": [args.sku]}, "last_id": "", "limit": 10})
    try:
        info = json.loads(info_out)["items"][0]
    except Exception as e:
        print("[enrich] 读回商品信息失败：", str(e)[:120], info_out[:200])
        return
    print("[enrich] 读回价格：%s %s（原样保留）" % (info.get("price"), info.get("currency_code")))

    # 颜色样本：config.images.color_sample 对应链接，或图库第2张
    cs_key = (cfg.get("images", {}) or {}).get("color_sample", "")
    color_url = urls.get(cs_key.replace(".jpg", ""), urls.get("colors", img_list[1] if len(img_list) > 1 else main_url))

    # 完整属性回填（从 v4 读回，避免丢失已填字段）
    a_out = api("/v4/product/info/attributes", {"filter": {"offer_id": [args.sku], "visibility": "ALL"},
                "last_id": "", "limit": 10, "sort_dir": "ASC"})
    try:
        rr = json.loads(a_out).get("result", [])
        if isinstance(rr, dict):
            rr = rr.get("items", [])
        cur = rr[0]
    except Exception:
        cur = {"attributes": attrs}
    cur_attrs = []
    for a in cur.get("attributes", []):
        vals = []
        for v in a.get("values", []):
            nv = {"value": v.get("value", "")}
            if v.get("dictionary_value_id"):
                nv["dictionary_value_id"] = v["dictionary_value_id"]
            vals.append(nv)
        cur_attrs.append({"id": a["id"], "complex_id": a.get("complex_id", 0), "values": vals})

    # 关键修复：v4 读回是异步的，attributes/update 刚补的属性可能还没生效就被旧快照覆盖。
    # 这里把本次要补的属性(attrs: config.api_extra_attributes + 富内容11254)按 id 合并覆盖，
    # 保证 import 一次就带上全部目标属性，不依赖读回时序。
    forced = {a["id"]: a for a in attrs}
    merged = {a["id"]: a for a in cur_attrs}
    merged.update(forced)
    cur_attrs = list(merged.values())
    print("[enrich] 合并后属性数 %d（强制覆盖 %d 个）" % (len(cur_attrs), len(forced)))

    pri = info.get("primary_image", [info.get("images", [""])[0]])[0] if isinstance(info.get("primary_image"), list) else info.get("primary_image", "")
    pri_imgs = [pri] if pri else []
    all_imgs = list(info.get("images", []))
    if pri and pri in all_imgs:
        all_imgs.remove(pri)
    # 尺寸从 config.pricing 读取（不要用写死的 10×10×5，会覆盖真实尺寸）
    pdims = cfg.get("pricing", {}) or {}
    item = {
        "offer_id": args.sku, "name": info["name"],
        "description_category_id": info["description_category_id"], "type_id": info["type_id"],
        "currency_code": info.get("currency_code", "CNY"), "price": info["price"],
        "dimension_unit": "cm", "weight_unit": "g",
        "depth": max(1, math.ceil(pdims.get("L", 0) or 1)),
        "width": max(1, math.ceil(pdims.get("W", 0) or 1)),
        "height": max(1, math.ceil(pdims.get("H", 0) or 1)),
        "weight": max(1, math.ceil(pdims.get("weight_g", 0) or 1)),
        "images": all_imgs, "color_image": color_url, "attributes": cur_attrs,
    }
    if pri_imgs:
        item["primary_image"] = pri
    imp = api("/v3/product/import", {"items": [item]})
    print("[enrich] 完整回填+颜色样本提交：", imp[:200])
    print("[enrich] 完成。请到后台查看内容评级（媒体/特征/描述）。")


def cmd_api_publish(args):
    """用 Ozon Seller API 生成 import payload / 提交商品（实测链路见 .workbuddy/memory/2026-12-09.md）。

    图片方案（2026-12-09 已实测确定）：
      * Seller API 无任何本地图片上传端点（/v1/image/upload、/v1/media/upload 等全 404）；
      * Ozon 自有 CDN 图片（https://ir-*.ozonstatic.cn/...）免鉴权公网直链，Ozon 服务器必能抓到；
        已实测：把 ozonstatic 链接作为 images 提交，Ozon 原样保存、商品前台可见。
      * 因此流程为：先用 UI 把图片上传一次到 Ozon（转存到 CDN），把拿到的链接用 cdn-cache add
        存入图库；之后 api-publish 用 --images-from-cache 自动取图，实现纯 API 一键上架。
      * 若 --images 省略且该 SKU 图库有链接，自动从图库取。
    """
    import subprocess, os
    cfg = load_config(args.sku)
    d = product_dir(cfg.get("_dir") or cfg["sku"])
    payload_path = d / "api_payload.json"
    if args.submit:
        # 提交已生成的 payload
        if not payload_path.exists():
            print("[api-publish] 没有 payload，请先不带 --submit 生成：python lotmi_pipeline.py api-publish %s" % args.sku)
            return
        # 2026-12-10 用户明确：作图一律先交米拉，图齐后再执行上架命令。
        # 硬性拦截：config.images.mila_approved != true 时不许提交，防止再拿 1688 原图直接上架。
        if not (cfg.get("images", {}) or {}).get("mila_approved"):
            print("[api-publish] 已拦截：图片尚未经米拉制作确认（config.images.mila_approved != true）。")
            print("  请先把作图交接单交给「图片制作」任务让米拉做完 3:4 俄文套图，")
            print("  图齐后在 config.json 的 images 里设 \"mila_approved\": true 再提交。")
            print("  （确需跳过请加 --skip-image-check，仅限临时测试。）")
            if not getattr(args, "skip_image_check", False):
                return
        env = {}
        ef = ROOT.parent / ".env.local"
        for raw in ef.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("'\"")
        cid, key = env["LOTMI_CLIENT_ID"], env["LOTMI_API_KEY"]
        # 坑（2026-12-09 实测）：api-seller.ozon.ru 在当前网络不通(000)，
        # api-seller.lotmi.cn 直连可达(200)；系统代理 55775 对该域名返回 502，必须 --noproxy '*'。
        api_base = env.get("LOTMI_API_BASE_URL", "https://api-seller.lotmi.cn").rstrip("/")
        if "ozon.ru" in api_base:
            api_base = "https://api-seller.lotmi.cn"
        tmp = Path(os.environ.get("TEMP", "/tmp")) / "import_payload.json"
        tmp.write_text(payload_path.read_text(encoding="utf-8"), encoding="utf-8")
        cmd = ["curl", "-sS", "--max-time", "120", "--noproxy", "*", "-X", "POST",
               api_base + "/v3/product/import",
               "-H", "Client-Id: " + cid, "-H", "Api-Key: " + key,
               "-H", "Content-Type: application/json",
               "-H", "User-Agent: WorkBuddy-API-Client/1.0",
               "--data-binary", "@" + str(tmp),
               "-w", "\n__HTTP__%{http_code}"]
        for attempt in range(3):
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            out = r.stdout or ""
            print("[api-publish] 尝试%d: %s" % (attempt + 1, out[-200:]))
            if "__HTTP__200" in out:
                break
        else:
            print("[api-publish] 提交失败（代理波动，请重试）")
            return
        # 解析 task_id 并查状态
        import re, json as _json
        m = re.search(r'\{"result":\{"task_id":(\d+)\}\}', out)
        if m:
            task_id = m.group(1)
            print("[api-publish] task_id=%s，等待后查状态：python api_client.py lotmi /v1/product/import/info '{\"task_id\":%s}'" % (task_id, task_id))
        return
    # dry-run：生成 payload
    p = json.load(open(d / "listing_plan.json", encoding="utf-8")) if (d / "listing_plan.json").exists() else {}
    pr = p.get("price_result", {})
    # 2026-12-10 修订：api-publish 必须自包含，不依赖先跑 prepare 生成 listing_plan.json。
    # 价格缺失时直接用定价函数现算（第一个变体），避免 price 为空导致提交失败。
    if not pr.get("ruble"):
        try:
            _vs = get_variants(cfg)
            pr = solve_price(_vs[0]["pricing"]) if _vs else {}
        except Exception as _e:
            pr = {}
    # 类目映射：从 config 的 ozon_category 读，没有则用已知默认
    cat = cfg.get("ozon_category") or {}
    dc = cat.get("description_category_id")
    ti = cat.get("type_id")
    if not dc or not ti:
        print("[api-publish] 缺少 ozon_category（description_category_id/type_id），请在 config.json 补：")
        print('  "ozon_category": {"description_category_id": 17027945, "type_id": 970741954}')
        print("  获取方法：curl 拉 /v1/description-category/tree 按 category_name/type_name 查找。")
        return
    img_urls = args.images  # 逗号分隔的公网 URL
    if not img_urls:
        # 自动从该 SKU 的 Ozon CDN 图库取（先用 cdn-cache add 存过链接）
        cached = _cdn_cache_get(cfg["sku"])
        if cached:
            urls = cached
            print("[api-publish] 从 Ozon CDN 图库取到 %d 张图：%s" % (len(urls), " | ".join(urls)))
        else:
            print("[api-publish] 需要 --images 公网可直链图片URL，或先用 cdn-cache add 存图库：")
            print("  python lotmi_pipeline.py cdn-cache add %s <ozonstatic链接1> [链接2 ...]" % args.sku)
            print("  说明：Seller API 无本地图片上传端点；图片须先经 UI 上传一次到 Ozon CDN 拿到直链。")
            return
    else:
        urls = [u.strip() for u in img_urls.split(",") if u.strip()]
    # 属性字典值（从已上架商品抄，全局通用）
    DICT = {85: 126745801, 4389: 90296}  # 无品牌 / Китай
    specs = [
        (4180, cfg["name"]), (4191, cfg.get("description", "")),
        (23171, " ".join(cfg.get("tags", []))), (9048, cfg["sku"]),
        (9024, cfg.get("vendor_code") or cfg["sku"]),
        (22390, cfg.get("attributes", {}).get("组合成类似的产品", {}).get("value", "")),
        (4384, cfg.get("attributes", {}).get("配套", {}).get("value", "")),
        (23249, "1"), (4389, "Китай"), (85, "Нет бренда"),
        (23536, "false"),
    ]
    if cfg.get("pricing", {}).get("weight_g"):
        specs.append((4497, str(cfg["pricing"]["weight_g"])))
    attrs = [{"id": i, "complex_id": 0,
              "values": [{"dictionary_value_id": DICT.get(i, 0), "value": v}]}
             for i, v in specs if v]
    # 2026-12-10 新增：不同类目有不同的必需属性（如化石类目 8229 Тип），
    # 从 config.api_extra_attributes 读取并合并，格式：{"8229": {"value":"Окаменелость","dictionary_value_id":0}}
    for _aid, _spec in (cfg.get("api_extra_attributes") or {}).items():
        # 支持单值 dict 或多值 list（如材料=Пластик+Ткань、用于=狗+猫）
        _specs = _spec if isinstance(_spec, list) else [_spec]
        _vals = []
        for _sp in _specs:
            _nv = {"dictionary_value_id": _sp.get("dictionary_value_id", 0), "value": _sp["value"]}
            _vals.append(_nv)
        attrs.append({"id": int(_aid), "complex_id": 0, "values": _vals})
    dims = cfg.get("pricing", {})
    # 2026-12-11 新增：内容评级「特征分」必填项 —— 商品重量/长宽高/每包数量。
    # 坑：这些属性 id 并非跨类目通用（戒指类目完全没有），必须先查该类目属性列表，
    #     只填类目里存在的 id，跳过已填 id，避免属性重复或无效属性报错。
    # 用户规则：配套(4384)无配件不填；每包数量(8513)基本固定 1；尺寸重量取商品本身。
    _feature_map = {
        4383: str(max(1, math.ceil(dims.get("weight_g", 0) or 1))),  # Вес товара, г
        8414: str(max(1, math.ceil(dims.get("H", 0) or 1))),          # Высота, см
        8415: str(max(1, math.ceil(dims.get("L", 0) or 1))),          # Длина, см
        8416: str(max(1, math.ceil(dims.get("W", 0) or 1))),          # Ширина, см
        8513: "1",                                                    # Количество в упаковке, шт
    }
    _existing_ids = {a["id"] for a in attrs}
    _need = {k: v for k, v in _feature_map.items() if k not in _existing_ids}
    if _need:
        try:
            _env = {}
            _ef = ROOT.parent / ".env.local"
            for _raw in _ef.read_text(encoding="utf-8").splitlines():
                _ln = _raw.strip()
                if _ln and not _ln.startswith("#") and "=" in _ln:
                    _k, _v = _ln.split("=", 1)
                    _env[_k.strip()] = _v.strip().strip("'\"")
            _cid, _key = _env["LOTMI_CLIENT_ID"], _env["LOTMI_API_KEY"]
            _base = _env.get("LOTMI_API_BASE_URL", "https://api-seller.lotmi.cn").rstrip("/")
            if "ozon.ru" in _base:
                _base = "https://api-seller.lotmi.cn"
            _abody = json.dumps({"description_category_id": dc, "type_id": ti, "language": "RU"})
            _atmp = Path(os.environ.get("TEMP", "/tmp")) / "cat_attrs.json"
            _atmp.parent.mkdir(parents=True, exist_ok=True)
            _atmp.write_text(_abody, encoding="utf-8")
            _acmd = ["curl", "-s", "--max-time", "20", "--noproxy", "*", "-X", "POST",
                     _base + "/v1/description-category/attribute",
                     "-H", "Client-Id: " + _cid, "-H", "Api-Key: " + _key,
                     "-H", "Content-Type: application/json", "--data-binary", "@" + str(_atmp)]
            _ar = subprocess.run(_acmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            _cat_ids = {a["id"] for a in json.loads((_ar.stdout or "").split("__HTTP__")[0]).get("result", [])}
            _filled = []
            for _aid, _val in _need.items():
                if _aid in _cat_ids:
                    attrs.append({"id": _aid, "complex_id": 0,
                                  "values": [{"dictionary_value_id": 0, "value": _val}]})
                    _filled.append("%s=%s" % (_aid, _val))
            print("  [特征补全] 按类目填入：%s（类目无此属性的已跳过）" % (", ".join(_filled) or "无"))
        except Exception as _e:
            print("  [特征补全] 查询类目属性失败，跳过自动补全：%s" % str(_e)[:80])
    item = {
        "offer_id": cfg["sku"], "name": cfg["name"],
        "description_category_id": dc, "type_id": ti,
        # 2026-12-10 实测：dimension_unit 必须写 "cm"（数值本就是 cm），
        # 写 "mm" 会让 Ozon 密度校验失败报 INCORRECT_DENSITY，尽管商品仍 imported。
        # 用 "cm" 后同一商品零错误导入。
        "dimension_unit": "cm", "weight_unit": "g",
        # 2026-12-10 实测：depth/width/height/weight 是 int32，传小数(如3.5)会报
        # "invalid value for int32 field depth: 3.5"；统一向上取整且最小为1。
        "depth": max(1, math.ceil(dims.get("L", 0) or 1)),
        "width": max(1, math.ceil(dims.get("W", 0) or 1)),
        "height": max(1, math.ceil(dims.get("H", 0) or 1)),
        "weight": max(1, math.ceil(dims.get("weight_g", 0) or 1)),
        # 2026-12-10 修正：Lotmi 价格字段是人民币(CNY)，后台读回 currency_code=CNY。
        # 之前误填卢布(pr["ruble"])，如手指环填 900（实际应为 ¥72）。改用人民币 pr["price"]。
        # 用户手填的价格不在此处覆盖——enrich 会原样读回；全新上架才走定价器人民币价。
        # 2026-12-10 最终修正（用户确认）：后台 price 框填的就是「最高价格」= 建议售价 × 1.2，
        # 预留 20% 给弹性提升/广告活动。划线价 old_price 与最低价 min_price 都不填（传 0 清空）。
        # 绝不把 max_price 填进 old_price——那是划线价，用户明确不要。
        "price": str(pr.get("max_price", "")),
        "old_price": "0",
        "min_price": "0",
        "images": urls, "primary_image": urls[0],
        "attributes": attrs,
    }
    payload = {"items": [item]}
    payload_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[api-publish] payload 已生成：%s" % payload_path)
    print("  类目 dc=%s type=%s | 属性 %d 个 | 后台price(最高价格) ¥%s = 建议售价¥%s×1.2 / 划线价与最低价不填（人民币；卢布参考 ₽%s）"
          % (dc, ti, len(attrs), item["price"], pr.get("price", ""), pr.get("ruble", "")))
    print("  图片: %s" % " | ".join(urls))
    print("  提交：python lotmi_pipeline.py api-publish %s --submit" % args.sku)
    print("  坑：price_out_of_range 说明价格超类目上限，调低 price 覆盖重试；URL 含 'lotmi' 会报 not_allowed_marketplace_name。")


def main():
    parser = argparse.ArgumentParser(description="Lotmi 上架流水线")
    sub = parser.add_subparsers(dest="cmd")

    p_list = sub.add_parser("list", help="列出商品配置")
    p_list.set_defaults(func=cmd_list)

    p_new = sub.add_parser("new", help="生成配置模板")
    p_new.add_argument("sku")
    p_new.set_defaults(func=cmd_new)

    p_price = sub.add_parser("price", help="计算售价与最高价格")
    p_price.add_argument("sku")
    p_price.set_defaults(func=cmd_price)

    p_check = sub.add_parser("check", help="分阶段校验配置")
    p_check.add_argument("sku")
    p_check.add_argument("--stage", choices=["fields", "images", "all"], default="all",
                         help="校验阶段，默认 all")
    p_check.set_defaults(func=cmd_check)

    p_handoff = sub.add_parser("handoff", help="生成图片制作任务交接单")
    p_handoff.add_argument("sku")
    p_handoff.set_defaults(func=cmd_handoff)

    p_status = sub.add_parser("status", help="查看双轨工作流状态")
    p_status.add_argument("sku")
    p_status.set_defaults(func=cmd_status)

    p_pf = sub.add_parser("prepare-fields", help="字段阶段准备（不依赖图片）")
    p_pf.add_argument("sku")
    p_pf.set_defaults(func=cmd_prepare_fields)

    p_pi = sub.add_parser("prepare-images", help="图片阶段准备（图到位后）")
    p_pi.add_argument("sku")
    p_pi.set_defaults(func=cmd_prepare_images)

    p_prepare = sub.add_parser("prepare", help="兼容旧命令：字段阶段+（图齐时）图片阶段")
    p_prepare.add_argument("sku")
    p_prepare.set_defaults(func=cmd_prepare)

    p_ui = sub.add_parser("ui-guide", help="新上架界面操作速查（坐标/弹窗/变体坑位）")
    p_ui.set_defaults(func=cmd_ui_guide)

    p_upload = sub.add_parser("upload", help="把 ready/*.jpg 复制到无中文上传目录 C:\\lotmi_upload")
    p_upload.add_argument("sku")
    p_upload.set_defaults(func=cmd_upload)

    p_rj = sub.add_parser("rich-json", help="按变体批量生成富内容 JSON（首个变体模板复用）")
    p_rj.add_argument("sku")
    p_rj.add_argument("--url", default="", help="上传后的 ozonstatic 图片 URL，替换 src/srcMobile")
    p_rj.add_argument("--template", default="", help="自定义模板路径，默认用 BFJ-1 基线 JSON")
    p_rj.set_defaults(func=cmd_rich_json)

    p_rev = sub.add_parser("review", help="上架后复盘：记录耗时/新坑/固化点（目标≤10分钟）")
    p_rev.add_argument("sku")
    p_rev.add_argument("--notes", default="", help="本次新坑/新发现，可多行")
    p_rev.add_argument("--minutes", default="", help="本次耗时（分钟）")
    p_rev.add_argument("--scripted", default="", help="已固化到脚本的改进点")
    p_rev.add_argument("--next", default="", help="下次优化目标")
    p_rev.set_defaults(func=cmd_review)

    p_clean = sub.add_parser("clean", help="清理上架残留（送回收站，可恢复）")
    p_clean.add_argument("--yes", action="store_true", help="确认执行清理")
    p_clean.set_defaults(func=cmd_clean)

    p_ap = sub.add_parser("api-publish", help="用 Seller API 生成/提交商品（图片自动从Ozon CDN图库取）")
    p_ap.add_argument("sku")
    p_ap.add_argument("--images", default="", help="公网可直链图片URL，逗号分隔，第一张主图；省略则从 cdn-cache 取")
    p_ap.add_argument("--submit", action="store_true", help="提交已生成的 api_payload.json")
    p_ap.add_argument("--skip-image-check", action="store_true", help="跳过米拉图片确认检查（仅限临时测试）")
    p_ap.set_defaults(func=cmd_api_publish)

    p_cc = sub.add_parser("cdn-cache", help="管理 Ozon CDN 图片链接图库（UI上传一次→存链接→API复用）")
    p_cc.add_argument("action", choices=["add", "get", "list", "remove"], help="操作")
    p_cc.add_argument("sku", nargs="?", default="", help="SKU（get/add/remove 需要）")
    p_cc.add_argument("urls", nargs="*", help="ozonstatic 图片链接（add 用，可多个）")
    p_cc.set_defaults(func=cmd_cdn_cache)

    p_en = sub.add_parser("enrich", help="完善内容评级：补特征属性+富内容(11254)+颜色样本(不动价格)")
    p_en.add_argument("sku")
    p_en.set_defaults(func=cmd_enrich)

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()
