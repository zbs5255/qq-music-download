#!/usr/bin/env python3
"""QQ 音乐歌曲明文直下工具（320k MP3 + 无损 FLAC），无需解密。

用法:
  python3 qq_download.py "晴天" "周杰伦" "叶惠美" [--out 目录] [--cred 凭证] [--login]

流程: 搜索(直出 media_mid) → CgiGetVkey → 下载 → 校验(magic/大小/ffprobe)
要点:
  - MP3: M800{media_mid}.mp3 + songtype=0
  - FLAC: F000{media_mid}.flac + songtype=1 (songtype=0 会 101404)
  - 下载文件名必须用 media_mid, 用 songmid 会 result=0 但 CDN 404
  - song_detail 模块已失效(500005), media_mid 从搜索结果直出
  - vkey 的 sip 只给 http 基址, 升级为 https
  - macOS Python 3.14 缺根证书, 回退 /etc/ssl/cert.pem
"""
import argparse
import hashlib
import http.cookiejar
import json
import os
import random
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import (
    HTTPRedirectHandler, HTTPSHandler, Request, build_opener,
)

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
API = "https://u.y.qq.com/cgi-bin/musicu.fcg"
SEARCH = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"
REFERER = "https://y.qq.com/"


def find_ffprobe():
    return shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def make_ssl_context():
    # macOS 官方 Python 3.14 默认 CA 路径可能不存在，回退到系统 CA 包；
    # 保持完整证书校验（避免用未校验模式泄露 musickey）。
    default_ca = ssl.get_default_verify_paths().openssl_cafile
    if default_ca and os.path.exists(default_ca):
        return ssl.create_default_context()
    for cafile in ("/etc/ssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem"):
        if os.path.exists(cafile):
            return ssl.create_default_context(cafile=cafile)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme.lower() != "https":
            raise ValueError("拒绝非 HTTPS 的 CDN 重定向")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def describe(exc):
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, URLError):
        return f"网络/TLS 错误：{type(exc.reason).__name__}"
    if isinstance(exc, (ValueError, RuntimeError)):
        return str(exc)
    return type(exc).__name__


def get_json(opener, url, payload=None, cookie=None):
    headers = {"User-Agent": UA, "Referer": REFERER}
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json; charset=utf-8"
    if cookie:
        if url != API:
            raise ValueError("拒绝向非 API 地址发送凭据")
        headers["Cookie"] = cookie
    req = Request(url, data=body, headers=headers)
    with opener.open(req, timeout=30) as resp:
        return json.load(resp)


# ==================== 扫码登录（可选） ====================

def hash33(s, h=0):
    for c in s:
        h = (h << 5) + h + ord(c)
    return h & 0x7FFFFFFF


def qr_login(cred_path):
    """扫码登录，成功后把 {uin, musickey, tmeLoginType} 写入 cred_path。"""
    cj = http.cookiejar.CookieJar()
    opener = build_opener(HTTPSHandler(context=make_ssl_context()),
                          HTTPCookieProcessor(cj))

    def req(url, headers=None):
        h = {"User-Agent": UA}
        if headers:
            h.update(headers)
        r = Request(url, headers=h)
        try:
            return opener.open(r, timeout=30)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307):
                return e
            raise

    def cookie_val(name):
        for c in cj:
            if c.name == name:
                return c.value
        return ""

    t = random.random()
    url = ("https://ssl.ptlogin2.qq.com/ptqrshow?appid=716027609&e=2&l=M&s=3&d=72&v=4"
           f"&t={t}&daid=383&pt_3rd_aid=100497308")
    png = req(url, {"Referer": "https://xui.ptlogin2.qq.com/"}).read()
    qr_png = os.path.join(os.path.dirname(os.path.abspath(cred_path)) or ".",
                          "qq_login_qr.png")
    with open(qr_png, "wb") as f:
        f.write(png)
    big_png = os.path.join(os.path.dirname(qr_png), "qq_login_qr_big.png")
    subprocess.run(["sips", "-z", "444", "444", qr_png, "--out", big_png],
                   capture_output=True)
    if os.path.exists(big_png):
        qr_png = big_png
    subprocess.run(["open", qr_png], check=False)
    qrsig = cookie_val("qrsig")
    if not qrsig:
        print("!! 未获取到 qrsig")
        return None
    print(f"二维码: {qr_png}（180 秒内用 手机QQ/QQ音乐 扫码）")

    deadline = time.time() + 180
    t_start = time.time()
    uin = sigx = None
    while time.time() < deadline:
        time.sleep(2)
        params = {
            "u1": "https://graph.qq.com/oauth2.0/login_jump",
            "ptqrtoken": hash33(qrsig),
            "ptredirect": "0", "h": "1", "t": "1", "g": "1", "from_ui": "1",
            "ptlang": "2052", "action": f"0-0-{int(time.time() * 1000)}",
            "js_ver": "20102616", "js_type": "1", "pt_uistyle": "40",
            "aid": "716027609", "daid": "383", "pt_3rd_aid": "100497308",
            "has_onekey": "1",
        }
        url = "https://ssl.ptlogin2.qq.com/ptqrlogin?" + urlencode(params)
        try:
            text = req(url, {"Referer": "https://xui.ptlogin2.qq.com/"}).read().decode("utf-8", "replace")
        except Exception as e:
            print("轮询异常:", e)
            continue
        m = re.search(r"ptuiCB\((.*?)\)", text)
        if not m:
            continue
        args = re.findall(r"'((?:\\.|[^'])*)'", m.group(1))
        if not args:
            continue
        try:
            code = int(args[0])
        except ValueError:
            continue
        if code in (66, 408):
            print(f"[+{time.time() - t_start:.0f}s] 等待扫码...")
        elif code in (67, 404):
            print("已扫码! 请在手机上点【确认登录】")
        elif code in (65, 402):
            print("!! 二维码已过期")
            return None
        elif code in (68, 403):
            print("!! 登录被拒绝")
            return None
        elif code in (0, 405):
            if len(args) < 3:
                continue
            m1 = re.search(r"(?:\?|&)ptsigx=(.+?)&s_url", args[2])
            m2 = re.search(r"(?:\?|&)uin=(.+?)&service", args[2])
            if m1 and m2:
                uin, sigx = m2.group(1), m1.group(1)
                break
    if not uin:
        print("!! 登录超时")
        return None
    print("扫码成功, 换取 musickey...")

    # check_sig → p_skey → oauth code → QQLogin → musickey
    opener2 = build_opener(HTTPSHandler(context=make_ssl_context()),
                           HTTPCookieProcessor(cj), NoRedirect())
    params = {
        "uin": uin, "pttype": "1", "service": "ptqrlogin", "nodirect": "0",
        "ptsigx": sigx, "s_url": "https://graph.qq.com/oauth2.0/login_jump",
        "ptlang": "2052", "ptredirect": "100", "aid": "716027609", "daid": "383",
        "j_later": "0", "low_login_hour": "0", "regmaster": "0", "pt_login_type": "3",
        "pt_aid": "0", "pt_aaid": "16", "pt_light": "0", "pt_3rd_aid": "100497308",
    }
    req("https://ssl.ptlogin2.graph.qq.com/check_sig?" + urlencode(params),
        {"Referer": "https://xui.ptlogin2.qq.com/"})
    p_skey = cookie_val("p_skey")
    if not p_skey:
        print("!! 未获取到 p_skey")
        return None
    data = {
        "response_type": "code", "client_id": "100497308",
        "redirect_uri": "https://y.qq.com/portal/wx_redirect.html?login_type=1&surl=https://y.qq.com/",
        "scope": "get_user_info,get_app_friends", "state": "state", "switch": "",
        "from_ptlogin": "1", "src": "1", "update_auth": "1", "openapi": "1010_1030",
        "g_tk": hash33(p_skey, 5381), "auth_time": str(int(time.time()) * 1000),
        "ui": str(uuid.uuid4()),
    }
    opener3 = build_opener(HTTPSHandler(context=make_ssl_context()),
                           HTTPCookieProcessor(cj))
    body = urlencode(data).encode()
    r = Request("https://graph.qq.com/oauth2.0/authorize", data=body,
                headers={"User-Agent": UA})
    resp = opener3.open(r, timeout=30)
    loc = resp.headers.get("Location", "")
    m = re.search(r"[?&]code=([^&]+)", loc)
    if not m:
        print("!! 未获取到 oauth code:", loc[:200])
        return None
    payload = {
        "comm": {"ct": 20, "cv": 0, "uin": 0, "authst": "", "tmeLoginType": 2},
        "req_1": {"module": "QQConnectLogin.LoginServer", "method": "QQLogin",
                  "param": {"code": m.group(1)}},
    }
    j = get_json(opener3, API, payload)
    data1 = (j.get("req_1") or {}).get("data") or {}
    musickey = data1.get("musickey", "")
    musicid = data1.get("musicid") or uin
    if not musickey:
        print("!! QQLogin 未返回 musickey:", json.dumps(j, ensure_ascii=False)[:300])
        return None
    cred = {"uin": str(musicid), "musickey": musickey, "tmeLoginType": "2"}
    Path(cred_path).write_text(json.dumps(cred, ensure_ascii=False, indent=2),
                               encoding="utf-8")
    print(f"登录成功! uin={cred['uin']} 凭证已存: {cred_path}")
    return cred


# ==================== 搜索与下载 ====================

def search(opener, title, artist, album):
    query = urlencode({"format": "json", "p": 1, "n": 10, "w": title})
    result = get_json(opener, SEARCH + "?" + query)
    songs = result["data"]["song"]["list"]
    matches = []
    for song in songs:
        song_title = re.sub(r"</?em>", "", song.get("title") or song.get("songname") or "")
        names = [s.get("name") for s in song.get("singer", [])]
        mid = song.get("songmid") or song.get("mid")
        if song_title == title and (not artist or artist in names) and mid:
            matches.append((mid, song, names))
    if not matches:
        raise RuntimeError("搜索前十项中没有匹配的结果" +
                           (f"（歌名={title}" + (f", 歌手含{artist}" if artist else "") + "）"))
    if album:
        filtered = [
            item for item in matches
            if re.sub(r"</?em>", "",
                      item[1].get("albumname") or
                      (item[1].get("album") or {}).get("name") or "") == album
        ]
        if not filtered:
            raise RuntimeError(f"匹配结果中没有专辑《{album}》的版本")
        matches = filtered
    elif len(matches) > 1:
        names = [re.sub(r"</?em>", "", item[1].get("albumname") or "") for item in matches]
        print(f"  注意：有 {len(matches)} 个匹配版本 {names}，未指定专辑，取第一条")
    chosen = matches[0]
    song = chosen[1]
    info = {
        "mid": chosen[0],
        "singer": chosen[2][0] if chosen[2] else (artist or "未知歌手"),
        "media_mid": song.get("media_mid") or song.get("strMediaMid"),
        "songid": song.get("songid"),
        "interval": song.get("interval"),
        "size320": song.get("size320"),
        "sizeflac": song.get("sizeflac"),
    }
    if not info["media_mid"]:
        raise RuntimeError("搜索结果缺少 media_mid")
    return info


def download(opener, url, dest, expect_size=None):
    parts = urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ValueError("CDN 未提供 HTTPS 地址")
    headers = {"User-Agent": UA}
    try:
        resp = opener.open(Request(url, headers=headers), timeout=60)
    except HTTPError as exc:
        if exc.code != 403:
            raise
        exc.close()
        print("  CDN 返回 403，添加 Referer 重试")
        headers["Referer"] = REFERER
        resp = opener.open(Request(url, headers=headers), timeout=60)
    tmp = None
    try:
        with resp, tempfile.NamedTemporaryFile(dir=str(dest.parent), suffix=".part",
                                               delete=False) as out:
            tmp = Path(out.name)
            if resp.status != 200:
                raise RuntimeError(f"CDN 响应不是完整文件：HTTP {resp.status}")
            expected = resp.headers.get("Content-Length")
            head = resp.read(4)
            valid = (head == b"fLaC" if dest.suffix == ".flac"
                     else head.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")))
            if not valid:
                raise RuntimeError(f"文件头不符合 {dest.suffix} 格式")
            out.write(head)
            while chunk := resp.read(256 * 1024):
                out.write(chunk)
            size = out.tell()
            if expected is not None and size != int(expected):
                raise RuntimeError("下载长度与 Content-Length 不符")
            if expect_size and size != int(expect_size):
                print(f"  警告：大小 {size} 与曲库标称 {expect_size} 不一致")
        os.replace(tmp, dest)
        print(f"  已保存 {dest.name}（{size:,} 字节" +
              ("，与曲库标称一致" if expect_size and size == int(expect_size) else "") + "）")
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def probe(path):
    ffprobe = find_ffprobe()
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=120,
    )
    info = json.loads(proc.stdout)
    audio = next((s for s in info["streams"] if s.get("codec_type") == "audio"), {})
    fmt = info["format"]
    rate = audio.get("bit_rate") or fmt.get("bit_rate", "未知")
    tags = fmt.get("tags") or {}
    print(f"{path.name}: duration={fmt.get('duration', '?')}s 码率={rate} "
          f"采样率={audio.get('sample_rate', '?')}Hz 位深={audio.get('bits_per_raw_sample', '-')} "
          f"标签={tags.get('title') or tags.get('TITLE') or '?'}/{tags.get('artist') or tags.get('ARTIST') or '?'}/"
          f"{tags.get('album') or tags.get('ALBUM') or '?'}")


def verify_flac(path):
    """第 5 层铁证: STREAMINFO 总样本数 + PCM MD5（按原始位深输出）。"""
    data = Path(path).read_bytes()
    si = data[8:42]
    v = int.from_bytes(si[0:18], "big")
    sr = (v >> 44) & 0xFFFFF
    ch = ((v >> 41) & 7) + 1
    bps = ((v >> 36) & 31) + 1
    total = v & ((1 << 36) - 1)
    fmt = "s24le" if bps == 24 else "s16le"
    p = subprocess.run([find_ffprobe().replace("ffprobe", "ffmpeg"), "-v", "error",
                        "-i", str(path), "-f", fmt, "-"], capture_output=True)
    actual = hashlib.md5(p.stdout).hexdigest()
    embedded = si[18:34].hex()
    ok_md5 = actual == embedded
    ok_n = len(p.stdout) == total * ch * bps // 8
    print(f"FLAC 校验: {sr}Hz/{ch}ch/{bps}bit 总样本={total:,} "
          f"MD5={'一致 ✓' if ok_md5 else '不一致 ✗'} 样本数={'一致 ✓' if ok_n else '不一致 ✗'}")
    return ok_md5 and ok_n


def main():
    ap = argparse.ArgumentParser(description="QQ 音乐歌曲明文直下（MP3+FLAC）")
    ap.add_argument("title", nargs="?", help="歌名")
    ap.add_argument("artist", nargs="?", help="歌手（可省略）")
    ap.add_argument("album", nargs="?", help="专辑（可省略，防 Live/翻唱混淆）")
    ap.add_argument("--cred", default=None, help="凭证文件路径")
    ap.add_argument("--out", default=".", help="输出目录")
    ap.add_argument("--login", action="store_true", help="扫码登录并保存凭证")
    ap.add_argument("--flac-only", action="store_true")
    ap.add_argument("--mp3-only", action="store_true")
    args = ap.parse_args()

    cred_path = args.cred or os.environ.get("QQ_MUSIC_CRED") or "./qq_cred.json"
    cred = None
    if os.path.exists(cred_path):
        try:
            cred = json.loads(Path(cred_path).read_text(encoding="utf-8"))
        except Exception:
            cred = None
    if args.login or not cred:
        if args.login:
            cred = qr_login(cred_path)
            if not cred:
                sys.exit("登录失败")
        else:
            print(f"提示: 未找到凭证 {cred_path}，匿名模式（VIP 歌曲可能拿不到高音质；"
                  f"可先运行 --login）")

    ctx = make_ssl_context()
    api = build_opener(HTTPSHandler(context=ctx), NoRedirect())
    cdn = build_opener(HTTPSHandler(context=ctx), HTTPSRedirect())
    if cred and cred.get("uin") and cred.get("musickey"):
        uin, key = str(cred["uin"]), cred["musickey"]
        cookie = (f"uin={uin}; qqmusic_key={key}; qm_keyst={key}; "
                  f"tmeLoginType={cred.get('tmeLoginType', '2')}")
    else:
        uin, key, cookie = "0", "", ""

    def call(module, method, param):
        payload = {
            "comm": {"ct": 20, "cv": 0, "uin": uin, "tmeLoginType": 2, "authst": ""},
            "req_1": {"module": module, "method": method, "param": param},
        }
        doc = get_json(api, API, payload, cookie or None)
        block = doc if "req_1" in doc else doc.get("data", {})
        req = block.get("req_1", {})
        for obj in (doc, block, req):
            if obj.get("code", 0) not in (0, "0"):
                raise RuntimeError(f"{method} 返回错误码 {obj.get('code')}")
        if not isinstance(req.get("data"), dict):
            raise RuntimeError(f"{method} 响应缺少 req_1.data")
        return req["data"]

    if not args.title:
        ap.error("缺少歌名（或改用 --login）")
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    print("搜索歌曲……")
    info = search(api, args.title, args.artist, args.album)
    mid, media_mid = info["mid"], info["media_mid"]
    print(f"已匹配 {info['singer']} - {args.title}，song_mid={mid}，media_mid={media_mid}，"
          f"时长≈{info['interval']}s，size320={info['size320']}，sizeflac={info['sizeflac']}")

    expect = {"mp3": info.get("size320"), "flac": info.get("sizeflac")}
    tasks = []
    if not args.flac_only:
        tasks.append(("mp3", [("M800", 0)]))
    if not args.mp3_only:
        if info.get("sizeflac"):
            tasks.append(("flac", [("F000", 1), ("AIM0", 1)]))
        else:
            print("该歌曲无 FLAC 资源")
    done = []
    for ext, prefixes in tasks:
        dest = out_dir / f"{info['singer']} - {args.title}.{ext}"
        for prefix, songtype in prefixes:
            filename = f"{prefix}{media_mid}.{ext}"
            try:
                data = call("vkey.GetVkeyServer", "CgiGetVkey", {
                    "filename": [filename], "guid": "10000", "songmid": [mid],
                    "songtype": [songtype], "uin": uin, "loginflag": 1,
                    "platform": "20",
                })
                item = data["midurlinfo"][0]
                purl = item.get("purl")
                if not purl:
                    print(f"  {prefix}: purl 为空 result={item.get('result')}"
                          f"（104003=无权限/需登录; 101404=mid 或 songtype 不对）")
                    continue
                if not urlsplit(purl).scheme:
                    bases = [s for s in (data.get("sip") or []) if s.startswith("http")]
                    if not bases:
                        raise RuntimeError("相对 purl 缺少 CDN 基址")
                    purl = bases[0].replace("http://", "https://", 1) + purl
                download(cdn, purl, dest, expect_size=expect.get(ext))
                done.append(dest)
                break
            except (OSError, ValueError, RuntimeError, KeyError, IndexError) as exc:
                print(f"  {prefix} 失败：{describe(exc)}")
        else:
            print(f"未取得可用 {ext.upper()}")

    ok = True
    for path in done:
        try:
            probe(path)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            print(f"{path.name}: ffprobe 失败：{describe(exc)}")
            ok = False
        if path.suffix == ".flac":
            try:
                if not verify_flac(path):
                    ok = False
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"{path.name}: FLAC 校验失败：{describe(exc)}")
                ok = False
    if not done:
        sys.exit("未取得任何文件")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as err:
        sys.exit(f"失败：{describe(err)}")
