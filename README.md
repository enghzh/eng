# Lotmi / Ozon Seller API 上架脚本

把 1688 商品整理成 Lotmi 卖家 API 可接受的 `import` payload，并完成定价、定价校验、属性字典核对、富内容生成、提交和读回验证。

> 仅供在拥有合法授权的商品与 API 账号时使用。仓库不含任何 API Key。

## 安装

```bash
git clone https://github.com/enghzh/eng.git
cd eng
pip install requests pillow
cp .env.example .env.local   # Windows: copy .env.example .env.local
```

编辑 `.env.local`，填入卖家后台的 `LOTMI_CLIENT_ID` 和 `LOTMI_API_KEY`。`.env.local` 已被 `.gitignore` 排除，请勿提交。

## 核心文件

| 文件 | 用途 |
|---|---|
| `lotmi_pipeline.py` | 全流程 CLI：`price` / `check` / `prepare` / `api-publish` / `enrich` / `review` / `cdn-cache` / `rich-json` |
| `api_client.py` | 通用 Seller API 请求客户端，可直接调用任意 endpoint |
| `examples/ballerina_submit.py` | 单款商品提交模板（2026-12 实测可用） |
| `examples/catprojector_submit.py` | 多变体/宠物玩具类目提交示例 |
| `examples/switch_submit.py` | 含视频属性的提交示例（21841=视频，21845=视频封面） |
| `examples/config.sample.json` | 商品配置样本：名称、俄文文案、标签、定价参数 |
| `docs/类目字典.md` | 已验证类目 ID、必填属性、字典值、踩坑记录 |

## 快速使用

```bash
python lotmi_pipeline.py --help
python lotmi_pipeline.py price <SKU>
python lotmi_pipeline.py check <SKU>
python lotmi_pipeline.py api-publish <SKU>
```

更常见的做法：复制 `examples/ballerina_submit.py`，改 `SKU`、`config.json`、类目 ID 和属性列表后直接运行。脚本会：

1. 读取 `products/<SKU>/config.json` 和 `pomf_urls.txt`
2. 生成单板块富内容 11254
3. 调 `/v3/product/import`
4. 轮询 `/v1/product/import/info`
5. 写回 `product_id.txt`

## 必须遵守的规则

- 币种 `CNY`；`price = 建议售价 × 1.2`（向上取整），`old_price = 0`，`min_price = 0`。
- 商品名、标签、描述**只用俄文西里尔字母**；拉丁转写/中文会触发 `DESCRIPTION_DECLINE` 或 `BR_hashtag_brand`。
- 图片 900×1200（3:4），不得有中文、网址、水印，否则触发 4194/4195。
- 顶层 `depth/width/height` 是 int32，小数必须 `math.ceil`。
- 富内容 11254 只保留一个板块，避免审核异常。
- 类目属性必须实时查字典并读回验证；不要照搬其他类目的属性 ID。
- 视频上传到属性 `21841 Видео: ссылка`；如果用户不要“视频封面”，**不要填 21845**。
- API 域名：`https://api-seller.lotmi.cn`（旧 ozon 域名在当前网络不通）；curl 需 `--noproxy '*'`。

更完整的 SOP 见 `docs/上架SOP.md`。

## 目录约定

```
products/<SKU>/
  config.json        # 商品配置与定价参数
  pomf_urls.txt      # 已上传图片直链，第一行是主图
  ready/*.jpg        # 900×1200 成品图
  product_id.txt     # 提交后生成
```

## License

MIT
