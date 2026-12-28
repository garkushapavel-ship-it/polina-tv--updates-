#!/usr/bin/env python3
"""Check Russian built-in M3U channel coverage in the generated Polina XMLTV."""
import gzip, json, re, urllib.request, xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

PLAYLIST = "https://raw.githubusercontent.com/ngrch/iptv/main/ru.m3u"
FEED = "epg/polina_epg.xml.gz"
OUT = Path("epg/russian-channel-check.json")

def local(tag): return tag.rsplit("}", 1)[-1]
def norm(value):
    value = value.lower().strip()
    value = re.sub(r"\s*\(?\s*[+]\s*\d{1,2}\s*\)?\s*$", "", value)
    value = re.sub(r"\s*\(?\s*(?:uhd|4k|fullhd|fhd|hd)\s*\)?\s*$", "", value)
    return re.sub(r"[^a-zа-яё0-9]", "", value)

def attrs(line):
    return {k:v for k,v in re.findall(r'([\w-]+)="([^"]*)"', line)}

req = urllib.request.Request(PLAYLIST, headers={"User-Agent":"PolinaTV-EPG-Check/1.0"})
with urllib.request.urlopen(req, timeout=60) as response:
    m3u = response.read().decode("utf-8-sig", "replace")
channels=[]
for line in m3u.splitlines():
    if line.startswith("#EXTINF"):
        a=attrs(line)
        name=line.rsplit(",",1)[-1].strip()
        if name and name.lower() not in ("поддержи плейлист на dalink.to/ngrch",):
            channels.append({"name":name,"id":a.get("tvg-id","")})

xml_channels={}
program_counts=Counter()
with gzip.open(FEED,"rb") as f:
    for event, elem in ET.iterparse(f, events=("end",)):
        tag=local(elem.tag)
        if tag=="channel":
            cid=elem.attrib.get("id","").strip()
            names=[(x.text or "").strip() for x in elem if local(x.tag)=="display-name"]
            if cid: xml_channels[cid]={"names":names,"norms":{norm(cid),*(norm(x) for x in names)}}
        elif tag=="programme":
            cid=elem.attrib.get("channel","").strip()
            if cid: program_counts[cid]+=1
        if tag in ("channel", "programme"): elem.clear()

by_norm={}
for cid,data in xml_channels.items():
    for key in data["norms"]:
        if key: by_norm.setdefault(key,[]).append(cid)

results=[]
for ch in channels:
    exact=ch["id"] in xml_channels if ch["id"] else False
    matched=[ch["id"]] if exact else []
    method="exact tvg-id" if exact else ""
    if not matched:
        for key in (norm(ch["id"]),norm(ch["name"])):
            if key and key in by_norm:
                matched=by_norm[key]; method="normalized id/name"; break
    count=sum(program_counts[cid] for cid in matched)
    results.append({**ch,"matched":bool(matched),"matchMethod":method,"xmltvIds":matched[:5],"programmeCount":count})

matched=sum(x["matched"] for x in results)
report={
 "playlistUrl":PLAYLIST,
 "feedUrl":"https://raw.githubusercontent.com/garkushapavel-ship-it/polina-tv--updates-/main/epg/polina_epg.xml.gz",
 "playlistChannelCount":len(results),
 "matchedChannelCount":matched,
 "unmatchedChannelCount":len(results)-matched,
 "channelsWithPrograms":sum(x["programmeCount"]>0 for x in results),
 "channelsWithoutPrograms":sum(x["matched"] and x["programmeCount"]==0 for x in results),
 "channels":results
}
OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
print(json.dumps({k:v for k,v in report.items() if k!="channels"},ensure_ascii=False,indent=2))
print("Unmatched channels:")
for x in results:
    if not x["matched"]: print("-",x["name"],"| tvg-id:",x["id"])
