"""Standalone local terminal client for live_archive.py. Requires the MCP Python SDK."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys


@asynccontextmanager
async def connect(grant):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    script = Path(__file__).resolve().with_name("live_archive.py")
    params = StdioServerParameters(command=sys.executable,
        args=["-B","-X","utf8",str(script),"serve","--grant",str(Path(grant).resolve())],
        env={k:os.environ[k] for k in ("PATH","SYSTEMROOT","USERPROFILE","TEMP","TMP","PYTHONPATH",
                                      "LOCALAPPDATA","APPDATA") if k in os.environ})
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            if tools != {"search_archive","read_source","describe_scope"}:
                raise RuntimeError("Unexpected server tools")
            yield session


async def request(session,name,**args):
    result = await session.call_tool(name,args)
    if result.is_error:
        return None
    return json.loads(result.content[0].text)


async def run(path):
    async with connect(path) as session:
        scope = await request(session,"describe_scope")
        if scope is None:
            return 1
        print("可查询的记录数",scope["total"])
        print("输入问题，输入结果序号查看出处，回车退出。")
        ids = []
        while True:
            try:
                text = (await asyncio.to_thread(input,"> ")).strip()
            except EOFError:
                break
            if not text:
                break
            if text.isdecimal() and len(text)<3 and 1<=int(text)<=len(ids):
                row = await request(session,"read_source",id=ids[int(text)-1])
                if row is None:
                    print("原记录已变化或不可用，请重新查询。")
                    ids = []
                else:
                    print(json.dumps(row["source"]["text"],ensure_ascii=False))
                continue
            rows = await request(session,"search_archive",query=text)
            if rows is None:
                print("无法核对资料或授权，未返回记录。")
                ids = []
                continue
            ids = [h["id"] for h in rows["hits"]]
            if not ids:
                print("没有查到可核对的记录。")
            for i,h in enumerate(rows["hits"],1):
                print(i,json.dumps(h["excerpt"],ensure_ascii=False))
    return 0


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grant",type=Path,required=True)
    try:
        sys.exit(asyncio.run(run(parser.parse_args().grant)))
    except Exception:
        sys.exit("请核对授权文件、MCP SDK 和本机环境。")
