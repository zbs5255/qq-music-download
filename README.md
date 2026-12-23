# QQ 音乐下载 Skill（Agent Skills 标准）

让 AI 编程助手（Codex / Claude Code / OpenCode / Cursor 等）获得"从 QQ 音乐下载 320k MP3 与无损 FLAC"的能力，走明文 CDN 直链，**无需解密 mgg2**，纯 Python3 标准库实现。

## 安装

把 `qq-music-download/` 目录整个放进你所用客户端的技能目录（推荐软链接，改一处全生效）：

| 客户端 | 放置位置 |
| --- | --- |
| Codex / 通用（Agent Skills 标准） | `~/.agents/skills/qq-music-download/` |
| Claude Code | `~/.claude/skills/qq-music-download/` |
| OpenCode | `~/.config/opencode/skills/qq-music-download/` |
| Cursor | `~/.cursor/skills/` 或 `~/.agents/skills/` |
| 仅某个项目 | 项目根目录 `.agents/skills/qq-music-download/`（随仓库提交，团队共享） |

也可以直接 `git clone` 本仓库后把目录拷贝/链接到上述位置。

## 使用

装好后对 AI 说"帮我下载周杰伦的晴天（无损）"即可自动触发；或直接运行脚本：

```bash
# 首次：扫码登录（生成二维码，用手机 QQ / QQ音乐扫码），凭证保存到本地
python3 scripts/qq_download.py --login --cred ~/qq_cred.json

# 下载（MP3 + FLAC 都下）
python3 scripts/qq_download.py "晴天" "周杰伦" "叶惠美" --cred ~/qq_cred.json --out ~/Music

# 只要其中一种
python3 scripts/qq_download.py "晴天" "周杰伦" --flac-only --cred ~/qq_cred.json
```

脚本自带完整校验：文件魔数、Content-Length、曲库标称大小、ffprobe 时长/码率/标签、FLAC 全量解码 MD5 比对。退出码非 0 表示有校验失败。

## 依赖与说明

- Python 3（仅标准库）+ 本机 `ffmpeg`/`ffprobe`（macOS: `brew install ffmpeg`）
- 登录凭证是**个人账号态**（`qq_cred.json` 含 uin/musickey），不要提交到仓库；不登录也能匿名下载部分歌曲，VIP/无损歌曲会拿不到
- macOS 官方 Python 3.14 缺根证书的问题脚本已自动处理
- 原理与踩坑记录见 [SKILL.md](SKILL.md)（含 11 条实际踩过的陷阱速查表）

## License

MIT
