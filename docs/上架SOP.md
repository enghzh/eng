# Lotmi API 上架 SOP（精简版）

## 1. 图片

- 每款独立目录：`products/<SKU>/`。
- 成品图统一 900×1200、3:4；主图放 `pomf_urls.txt` 第一行。
- 图片不得出现中文、拉丁品牌词、1688 网址或其他平台水印，否则审核会清空图片（4194/4195）。
- 若素材带中文水印：优先用 AI 擦除；OpenCV 顶帽+inpaint 容易留白点残影。
- 图床：pomf 直链，上传后把 `pomf2.lain.la` 换成 `pomf.lain.la`；429 时退避重试；同文件按 md5 复用 URL。

## 2. 定价

- 所有价格用 CNY。
- `price = solve_price()['max_price'] = 建议售价 × 1.2` 向上取整。
- `old_price = 0`、`min_price = 0`。
- 库存用户自填；预留 0；不碰 FBP/FBO 相关字段。

## 3. 文案

- 标题、标签、描述、属性文本只用俄文西里尔；标签格式 `#标签`，内部无空格。
- 颜色必须与 SKU 一致；不同颜色需要差异化命名，避免被判重复商品。
- 不要写“随机颜色/颜色随机/на выбор”等暗示混卖的文案（会触发 BR_ASSORTMENT）。

## 4. 类目与属性

- 先拉类目树和属性字典，再决定属性 ID 与 dictionary_value_id。
- 必填属性按接口 `is_required` 为准；有些类目 `8229` 虽然接口显示非必填，但提交时仍要写。
- 提交后用 `/v4/product/info/attributes` 读回；接口偶发空返回，重试 3–5 次再判断失败。
- `8229` 读回不显示通常是 type 自动满足，只要 import `errors=[]` 即正常。

## 5. 富内容

- 属性 11254 只保留一个 `chess` 板块，`reverse=false`。
- 主图同时写入 `primary_image`、`color_image` 和富内容首图。
- 原有 11254 必须先剔除再追加，避免重复板块。

## 6. 提交与验证

```python
import json, subprocess
# POST /v3/product/import  -> task_id
# POST /v1/product/import/info -> status=imported / errors=[]
```

读回检查：价格、币种、图片数量、主图、尺寸、重量、属性、富内容板块数。

## 7. 常见审核错误

| 错误 | 原因 | 处理 |
|---|---|---|
| `DESCRIPTION_DECLINE` | 名称/标签含中文、拉丁转写、品牌或营销词 | 改成纯俄文西里尔后重建 |
| `4194/4195` | 图片含中文、网址、水印 | 擦除或换干净图 |
| `invalid value for int32 field depth` | 尺寸有小数 | `math.ceil` |
| `BR_ASSORTMENT` | 文案暗示随机颜色/混卖 | 改为客观描述 |
