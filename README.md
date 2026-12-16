# Mesh Spirits 铭文存档

本仓库保存 Mesh Spirits Ordinals 收藏集的编号映射、铭文图片和完整性核验记录。

## 项目内容

| 路径 | 说明 |
| --- | --- |
| `meta.json` | 收藏集元数据 |
| `inscriptions.json` | 收藏编号与铭文 ID 的映射，结构参照 MeshBeatles |
| `logo.webp` | 收藏集标志 |
| `img/1.webp`–`img/4223.webp` | 按收藏编号命名的铭文图片 |
| `img/manifest.json` | 图片编号、铭文 ID、文件大小和 SHA-256 清单 |
| `onchain_image_verification.json` | 本地图片与比特币 reveal 交易铭文内容的逐项比较结果 |
| `download_inscriptions.py` | 从 Satflow 铭文内容端点下载并检查图片 |
| `verify_onchain_images.py` | 从公开交易 API 提取链上铭文内容，并与本地文件逐字节比较 |
| `fetch_inscriptions.py` | 使用 Satflow API 刷新编号映射；需要 API key |

## 核验结果

- 共 **4,223** 条编号映射，编号从 1 到 4223。
- 本地保存 **4,223** 张 WebP 图片，文件名与收藏编号一致。
- 所有图片均与对应铭文 reveal 交易中的内容逐字节匹配：**4,223/4,223**。
- 图片 SHA-256 位于 `img/manifest.json`；链上与本地 SHA-256 及逐项结果位于 `onchain_image_verification.json`。

## 下载图片

需要 Python 3 标准库和网络连接。脚本读取 `inscriptions.json`，下载图片到 `img/`，并在全部成功后更新 `img/manifest.json`。

```sh
python3 download_inscriptions.py
```

## 重新核对链上内容

脚本从公开比特币交易 API 获取原始交易，解析 Taproot reveal witness 中的铭文内容，并按 SHA-256 比较本地图片。无需钱包或 API key。

```sh
python3 verify_onchain_images.py
```

逐项结果写入 `onchain_image_verification.json`。网络服务限流时可稍后重跑；脚本会保留成功项目的进度并继续未完成项目。

## 刷新编号映射

`fetch_inscriptions.py` 通过 Satflow API 获取铭文 ID 和集合编号。运行时会以隐藏输入方式询问 API key；该 key 不会写入仓库。当前存档已包含完整的 `inscriptions.json`，查看和核验现有数据不需要 API key。

```sh
python3 fetch_inscriptions.py
```

## 数据来源

- [Satflow Mesh Spirits 收藏集](https://www.satflow.com/ordinals/meshspirit)
- [MeshBeatles inscriptions.json 格式参考](https://github.com/MetaSuperMonkey/MeshBeatles/blob/main/inscriptions.json)
- [Satflow 铭文内容端点](https://ord.satflow.com/content/)
- [公开 Bitcoin 交易 API 文档](https://mempool.chainquery.com/docs/api/rest)
