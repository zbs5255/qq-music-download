---
name: qq-music-download
description: 从 QQ 音乐下载歌曲明文直链（320k MP3 / 无损 FLAC），无需解密 mgg2。当用户要求下载/获取某首 QQ 音乐歌曲、抓取周杰伦等歌手曲目、或提到 QQ 音乐、CgiGetVkey、media_mid、FLAC 直下时使用。
---

# QQ 音乐歌曲明文直下（MP3 + FLAC，无需解密）

通过 QQ 音乐 Web API 拿到 CDN 直链，直接下载 320k MP3 与无损 FLAC。
**优先使用本 skill 自带的脚本**；仅当需要理解原理或脚本不满足需求时才手拼请求。

## 快速使用

```bash
# 已有凭证时（凭证文件含 uin/musickey/tmeLoginType）
python3 scripts/qq_download.py "晴天" "周杰伦" "叶惠美" --cred /path/to/qq_cred.json --out 目录

# 首次使用：扫码登录（生成二维码图片，用手机 QQ/QQ音乐 扫码，180 秒内确认）
python3 scripts/qq_download.py --login --cred /path/to/qq_cred.json

# 常用参数: --flac-only / --mp3-only / --out
```

脚本自带全部校验（文件魔数、Content-Length、曲库标称大小、ffprobe、FLAC 逐样本 MD5），
退出码非 0 表示有校验失败。凭证 JSON 格式：`{"uin": "...", "musickey": "...", "tmeLoginType": "2"}`。
无凭证也可匿名跑，但 VIP/无损歌曲可能拿不到（result=104003 即需登录）。

依赖：Python3 标准库 + 本机 ffmpeg/ffprobe（macOS 上找不到 ffprobe 时可设 PATH 或改用 brew 路径）。
macOS 官方 Python 3.14 可能缺默认 CA，脚本会自动回退 `/etc/ssl/cert.pem`，无需干预。

## 核心流程（手工实现时照此办理）

1. **搜索拿 media_mid**（不要先调 song_detail，该模块已失效，恒返回 500005）：
   `GET https://c.y.qq.com/soso/fcgi-bin/client_search_cp?format=json&p=1&n=10&w={歌名}`
   从 `data.song.list[]` 取 `songmid`、`media_mid`、`songid`、`interval`、`size320`、`sizeflac`。
   用歌名精确匹配 + 歌手 + 专辑过滤，防止命中 Live/翻唱版本。
2. **换直链**：`POST https://u.y.qq.com/cgi-bin/musicu.fcg`，模块 `vkey.GetVkeyServer`，
   方法 `CgiGetVkey`，param：
   ```json
   {"filename": ["M800{media_mid}.mp3"], "guid": "10000", "songmid": ["{songmid}"],
    "songtype": [0], "uin": "{uin}", "loginflag": 1, "platform": "20"}
   ```
   - MP3：文件名前缀 `M800`，`songtype=0`
   - FLAC：文件名前缀 `F000`，**必须 `songtype=1`**（songtype=0 会报 101404）
   - 需要登录时带 Cookie：`uin={uin}; qqmusic_key={musickey}; qm_keyst={musickey}; tmeLoginType=2`，
     且 Header 带 `Referer: https://y.qq.com/`
3. **拼 URL**：取 `data.midurlinfo[0].purl`（相对路径），基址用 `data.sip[]` 中任意一个，
   **sip 全是 http，必须替换成 https** 再拼接。
4. **下载**：直接 GET 该 URL。CDN 可能回 403，带 `Referer: https://y.qq.com/` 重试即可。
5. **校验**（至少做到第 3 层）：
   ① 文件魔数（MP3: `ID3` 或 `\xff\xfb` 系帧头；FLAC: `fLaC`）
   ② 实际字节数 == 响应 Content-Length
   ③ 实际字节数 == 搜索结果的 `size320`/`sizeflac`
   ④ ffprobe 时长≈`interval`、码率、标签正确
   ⑤ FLAC 铁证：STREAMINFO 的总样本数 + 用 ffmpeg 全量解码后按原始位深输出 PCM
      （16-bit 用 `s16le`，24-bit 用 `s24le`）算 MD5，与 STREAMINFO 内嵌 MD5 比对。

## 陷阱速查（都实际踩过）

| 症状 | 原因 / 解法 |
| --- | --- |
| song_detail 恒返回 500005 | 模块已失效；media_mid 直接从搜索结果取 |
| vkey 返回 result=0 且 purl 为空 | 文件名用了 `F000{songmid}.flac` 之类错误 mid；**必须用 media_mid**，songmid 会让 CDN 404 |
| FLAC 请求 result=101404 | `songtype` 必须传 1 |
| result=0 但以为能下 | result=0 ≠ 可下载；以 purl 非空为准 |
| 直链下载 403 | 加 `Referer: https://y.qq.com/` |
| purl 拼出来连不上 | sip 只有 http 基址，需手动升级为 https |
| VIP/无损拿不到 | 匿名无权限（result=104003），先 `--login` 扫码 |
| macOS 官方 Python 3.14 SSL 报错 | 缺默认 CA，回退 `ssl.create_default_context(cafile="/etc/ssl/cert.pem")` |
| 下载 FLAC 尾部刷 `invalid sync code` 警告 | QQ 源文件的正常瑕疵，非损坏，可忽略 |
| FLAC MD5 对不上 | 解码输出位深选错：24-bit 必须用 `s24le`（s16le 会全错） |
| 搜到 Live/翻唱版本 | 用专辑名二次过滤（搜索结果里 albumname 可能带「(Live)」等后缀） |

## 深入背景（可选）

本 skill 只需 SKILL.md 和本目录脚本即可工作。如果原作者另有过程文档
（完整下载实录与验证细节、mgg2 加密与 QR 登录原理、早期工作脚本），
可作为扩展阅读，但不影响使用。

