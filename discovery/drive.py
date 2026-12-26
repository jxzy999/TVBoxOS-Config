"""Classify drive dependencies without loading a plugin, resolving links or reading account data."""

import json
import re
from unicodedata import normalize
from urllib.parse import unquote

# A name like 百度资源 or a generic cloud CDN does not imply drive access.
DRIVE_URL = re.compile(
    r"(?i)(?:^|[/.])(?:pan\.quark\.cn|(?:pan|yun)\.baidu\.com|(?:alipan|aliyundrive)\.com|"
    r"(?:drive|fast)\.uc\.cn|cloud\.189\.cn|(?:pan|yun)\.xunlei\.com|115\.com|115cdn\.com|"
    r"(?:123pan|123684|123865|123912)\.com|123pan\.cn|caiyun\.139\.com|yun\.139\.com|"
    r"pan\.wo\.cn|drive\.google\.com|onedrive\.live\.com)(?:[/:?#\"\s]|$)"
)
DRIVE_WORDS = re.compile(
    r"网盘|云盘|云硬盘|盘搜|搜盘|四盘|全盘|聚盘|觅盘|趣盘|115分享|光鸭社区|夸克盘|百度盘|阿里盘|天翼盘|UC盘|迅雷盘|[多双]盘搜索",
    re.IGNORECASE,
)
DRIVE_API = re.compile(
    r"(?i)^csp_(?:pan(?:webshare|config|123|cms|guangya|uc|ali|baidu|tianyi|quark|xunlei|hj|sou|search|market)|"
    r"my(?:pan|drive|cloud)|fish(?:cloud|drive)|duopan|aipan|mipan|kkpan|qupanso|[by]panso|s_zps|"
    r"soai(?:aipan|pansoo|quanpan)|fakeai115share|tgyun(?:doubanpan|pan)|"
    r"quark|aliyundrive|baidupan|alipan|yunpan)"
)
# Mixed or opaque plugins can support more than one type of playback. Keep them out
# of the unattended route, without claiming they require a login on every title.
REVIEW_API = re.compile(
    r"(?i)^csp_(?:wogg|mogg|wobg|seedhub|hjzhencai|gying|qiwei|pomo|shuangxing|jike$|"
    r"yidong4k|woniu|shequ(?:yd|123|won)|zhinan|4kzhinan|fourkzn|kzn$|ainew|aiqwmkv|jiansou|"
    r"libvio|banyundao|dianyingyunji|kongbai$)"
)


def drive_class(item):
    """Return a non-empty reason to exclude this entry, or '' for no drive evidence."""
    name = re.sub(r"[\W_]+", "", normalize("NFKC", str(item.get("name", ""))))
    api = str(item.get("api", "")).strip()
    detail = unquote(json.dumps([item.get(k) for k in ("api", "url", "ext", "key")], ensure_ascii=False))
    if DRIVE_URL.search(detail):
        return "网盘服务地址"
    if DRIVE_WORDS.search(name) or DRIVE_API.search(api):
        return "网盘入口或盘搜标识"
    if re.search(r'(?i)"(?:cloud[-_]?drive|quark|baidupan|alipan|aliyundrive|ucdrive|yunpan)"\s*:', detail):
        return "配置含网盘依赖（含混合线路）"
    if re.search(r'(?i)[?&]type=(?:dquark|quark|baidupan|alipan)(?=[&#"\s]|$)', detail):
        return "疑似网盘参数（待复核）"
    if REVIEW_API.search(api):
        return "疑似网盘聚合（待复核）"
    return ""
