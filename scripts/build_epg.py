#!/usr/bin/env python3
"""Build a merged XMLTV feed for Polina TV from public XMLTV sources."""
import gzip, io, json, os, re, tarfile, urllib.request, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

SOURCES = [
    ("uniq-1lot", "http://1lot.tv/epg/epg.xml"),
    ("uniq-iptvcinema", "http://epg.iptvcinema.ru/epg.gz"),
    ("uniq-iptvx-lite", "https://iptvx.one/epg/epg_lite.xml.gz"),
    ("uniq-teleguide", "http://www.teleguide.info/download/new3/xmltv.xml.gz"),
    ("gabbarit-backup", "https://gabbarit.epg.one/epg_1.xml.gz"),
]
# DRM-Play publishes per-provider XMLTV URLs in its public catalogue pages.
# Discover exact URLs at build time instead of hard-coding guessed endpoints.
DRM_PLAY_CATALOGS = [
    ("drmplay-kbc", "https://epg1.drm-play.com/?prov=kbc"),
    ("drmplay-cineman", "https://epg1.drm-play.com/?prov=cineman"),
    ("drmplay-velilla", "https://epg1.drm-play.com/?prov=velilla"),
    ("drmplay-minimax", "https://epg1.drm-play.com/?prov=minimax"),
    ("drmplay-minimax-full", "https://epg1.drm-play.com/?prov=minimax_full"),
    ("drmplay-catcast", "https://epg1.drm-play.com/?prov=catcast"),
]
OUT = Path("epg")
OUT.mkdir(exist_ok=True)
HEADERS = {"User-Agent": "PolinaTV-EPG-Builder/1.0"}

def unpack(data):
    # Handle gzip, zip, tar/tar.gz and plain XML regardless of filename suffix.
    if data.startswith(b"\x1f\x8b"):
        data = gzip.decompress(data)
    if data.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            candidates = [n for n in z.namelist() if n.lower().endswith((".xml", ".xmltv"))]
            if not candidates: raise ValueError("ZIP contains no XML")
            data = z.read(candidates[0])
    elif data.startswith(b"ustar") or (len(data) > 262 and data[257:262] == b"ustar"):
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as t:
            members = [m for m in t.getmembers() if m.isfile() and m.name.lower().endswith((".xml", ".xmltv"))]
            if not members: raise ValueError("TAR contains no XML")
            f = t.extractfile(members[0])
            if f is None: raise ValueError("Cannot read XML from TAR")
            data = f.read()
    return data

def local(tag):
    return tag.rsplit("}", 1)[-1]

channels = {}
programmes = {}
source_report = []
def discover_drmplay_sources():
    """Read XMLTV URLs advertised by DRM-Play provider catalogue pages."""
    found = []
    for name, page_url in DRM_PLAY_CATALOGS:
        report = {"name": name, "url": page_url, "status": "failed", "channels": 0, "programmes": 0}
        try:
            req = urllib.request.Request(page_url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=45) as response:
                html = response.read().decode("utf-8", "replace")
            candidates = re.findall(r'(?:x-tvg-url|url-tvg)\s*=\s*["\']([^"\']+)', html, flags=re.I)
            urls = []
            for candidate in candidates:
                for item in re.split(r'[;,\s]+', candidate.strip()):
                    item = item.strip().rstrip('"\'')
                    if item.startswith(("https://", "http://")) and item not in urls:
                        urls.append(item)
            if not urls:
                links = re.findall(r'href=["\']([^"\']+\.xml(?:\.gz)?(?:\?[^"\']*)?)["\']', html, flags=re.I)
                urls = [urllib.parse.urljoin(page_url, u) for u in links]
            if not urls:
                raise ValueError("No XMLTV URL advertised on provider page")
            for index, url in enumerate(urls):
                found.append((f"{name}-{index+1}", url))
            report.update(status="discovered", feedUrls=urls)
        except Exception as exc:
            report["error"] = str(exc)[:400]
        source_report.append(report)
    return found

SOURCES = SOURCES + discover_drmplay_sources()
for name, url in SOURCES:
    report = {"name": name, "url": url, "status": "failed", "channels": 0, "programmes": 0}
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=90) as response:
            payload = response.read()
        xml = unpack(payload)
        root = ET.fromstring(xml)
        if local(root.tag) != "tv":
            raise ValueError("Root element is not XMLTV <tv>")
        src_channels, src_programmes = 0, 0
        for node in root:
            kind = local(node.tag)
            if kind == "channel":
                cid = node.attrib.get("id", "").strip()
                if not cid: continue
                if cid not in channels:
                    channels[cid] = ET.Element("channel", {"id": cid})
                    src_channels += 1
                target = channels[cid]
                known = {(local(c.tag), (c.text or "").strip()) for c in target}
                for child in node:
                    sig = (local(child.tag), (child.text or "").strip())
                    if sig not in known:
                        target.append(child)
                        known.add(sig)
            elif kind == "programme":
                cid = node.attrib.get("channel", "").strip()
                start = node.attrib.get("start", "").strip()
                stop = node.attrib.get("stop", "").strip()
                title = next(((c.text or "").strip() for c in node if local(c.tag) == "title"), "")
                if not cid or not start or not title: continue
                key = (cid, start, stop, title.casefold())
                if key not in programmes:
                    programmes[key] = node
                    src_programmes += 1
        report.update(status="ok", channels=src_channels, programmes=src_programmes, bytes=len(payload))
    except Exception as exc:
        report["error"] = str(exc)[:500]
    source_report.append(report)

if not channels and not programmes:
    raise SystemExit("No XMLTV source could be parsed; refusing to replace the last good feed")

root = ET.Element("tv", {"generator-info-name": "Polina TV EPG Builder", "generator-info-url": "https://github.com/garkushapavel-ship-it/polina-tv--updates-"})
for cid in sorted(channels):
    root.append(channels[cid])
# Prioritize channels present in Polina TV's built-in Russian playlist.
playlist_ids = set()
try:
    req = urllib.request.Request("https://raw.githubusercontent.com/ngrch/iptv/main/ru.m3u", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=45) as response:
        playlist_text = response.read().decode("utf-8-sig", "replace")
    for line in playlist_text.splitlines():
        if line.startswith("#EXTINF"):
            match = re.search(r'tvg-id="([^"]+)"', line)
            if match:
                playlist_ids.add(match.group(1).strip())
except Exception as exc:
    source_report.append({"name": "polina-built-in-playlist-priority", "status": "failed", "error": str(exc)[:300]})

for key in sorted(programmes, key=lambda item: (0 if item[0] in playlist_ids else 1, item[0], item[1], item[2], item[3])):
    root.append(programmes[key])

xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
with (OUT / "polina_epg.xml.gz").open("wb") as raw:
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, compresslevel=6) as gz:
        gz.write(xml_bytes)

summary = {
    "generatedAt": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    "channelCount": len(channels),
    "programmeCount": len(programmes),
    "sources": source_report,
    "feedUrl": "https://raw.githubusercontent.com/garkushapavel-ship-it/polina-tv--updates-/main/epg/polina_epg.xml.gz"
}
(OUT / "status.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2))
