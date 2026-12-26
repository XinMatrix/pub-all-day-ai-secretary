"""Optional traffic for the owner's explicitly configured named routes only."""
import asyncio
import getpass
import hashlib
import json
import math
import time
from pathlib import Path

import aiohttp
from pc_archive import protect, unprotect

ENDPOINT = "https://restapi.amap.com/v5/direction/driving"
_cache = {}


def point(value):
    lng,lat = (float(x) for x in value.split(","))
    if not (73 <= lng <= 136 and 3 <= lat <= 54):
        raise ValueError("Expected GCJ-02 longitude,latitude")
    return f"{lng:.6f},{lat:.6f}"


def route_id(title):
    return hashlib.sha256(title.strip().encode()).hexdigest()[:32]


def config(root, owner, route):
    path = Path(root)/("routes-"+owner+".d80")
    if not path.exists():
        return None
    return json.loads(unprotect(path.read_bytes())).get(route)


def duration(data):
    if data.get("status") != "1":
        raise ValueError("No route")
    seconds = int(data["route"]["paths"][0]["cost"]["duration"])
    if not 30 <= seconds <= 86400:
        raise ValueError("Invalid journey")
    return seconds


async def estimate(root, owner, route):
    if not route:
        return 0
    try:
        item = await asyncio.to_thread(config,root,owner,route)
        if not item:
            return 0
        cache_key = (owner,route,hashlib.sha256(json.dumps(item,sort_keys=True).encode()).digest())
        last, value = _cache.get(cache_key,(-math.inf,0))
        if time.monotonic()-last < 300:
            return value
        params = dict(origin=point(item["start"]),destination=point(item["end"]),
                      key=item["key"],strategy="32",show_fields="cost")
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as client:
            async with client.get(ENDPOINT,params=params,allow_redirects=False) as response:
                response.raise_for_status()
                value = duration(await response.json())
        _cache[cache_key] = time.monotonic(),value
        return value
    except Exception:
        return 0  # Do not log exceptions containing the key or any coordinates.


if __name__ == "__main__":
    import argparse
    from research import owner_id
    from types import SimpleNamespace
    parser = argparse.ArgumentParser(description="Configure or revoke a local traffic route")
    parser.add_argument("root",type=Path)
    parser.add_argument("--remove",action="store_true")
    args = parser.parse_args()
    keyfile=args.root/"phone.pub"
    if not keyfile.is_file():
        raise SystemExit("Pair the phone first")
    path = args.root/("routes-"+owner_id(SimpleNamespace(file=keyfile))+".d80")
    rows = json.loads(unprotect(path.read_bytes())) if path.exists() else {}
    rid = route_id(input("路线名 ").strip())
    if args.remove:
        rows.pop(rid,None)
    else:
        print("使用该路线时会把下列起终点发给高德计算驾车时长。")
        rows[rid]=dict(start=point(input("起点 经度,纬度 ")),end=point(input("终点 经度,纬度 ")),
                       key=getpass.getpass("高德 Web 服务 Key "))
    temp=path.with_suffix(".tmp")
    temp.write_bytes(protect(json.dumps(rows).encode()))
    temp.replace(path)
