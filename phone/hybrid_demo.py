"""Synthetic retrieval benchmark. No production configuration or user data readers."""

import argparse
import datetime as dt
import statistics
import time
from pathlib import Path

from hybrid_memory import Index, KINDS, LocalEncoder, Record, Scope, grounded_reply

NOW = dt.datetime(2032, 6, 15, 18, 0)
DAY = NOW.replace(hour=0)
PUBLIC = Scope("synthetic-A", KINDS)


def fixtures():
    def row(key, kind, hours, text, *args, **kw):
        return Record(key, kind, NOW - dt.timedelta(hours=hours), text, *args, **kw)

    data = [
        row("hot", "voice", 4, "晚上吃火锅，去南街那家。", "confirmed", series="dinner", tags="晚餐"),
        row(
            "dish",
            "voice",
            2,
            "算了，改吃麻食，去北门的陕西面馆。",
            "confirmed",
            series="dinner",
            tags="晚餐",
        ),
        row("idea", "voice", 48, "下次可能去湖边露营，还没定。", "tentative"),
        row("camp", "diary", 39, "行程取消，周末不去湖边露营了。", "cancelled", series="trip"),
        row("camp-old", "voice", 53, "周末约好了去湖边扎帐篷。", "confirmed", series="trip"),
        row("trip", "diary", 42, "出差那晚住在海棠宾馆，房间临街很吵。"),
        row("menu", "memory", 78, "我对花生过敏，点菜要避开花生酱。", "confirmed"),
        row("sweet", "memory", 600, "我喜欢低糖甜点，咖啡只喝美式。", "confirmed"),
        row("budget", "diary", 8, "白鹭项目的样品报价是每件七十二元，含运费。"),
        row("cost", "diary", 12, "云雀项目的包装预算改为九百元。"),
        row("invoice", "task", 12, "把白鹭项目的发票交给财务。", "open", due=DAY + dt.timedelta(hours=19)),
        row("past", "task", 55, "把白鹭项目的合同交给法务。", "done", due=DAY - dt.timedelta(hours=6)),
        row("books", "task", 35, "去图书馆还书，带上借阅卡。", "open", due=DAY + dt.timedelta(hours=20)),
        row("pills", "task", 30, "去药房取爷爷的降压药。", "open", due=DAY + dt.timedelta(hours=33)),
        row("car", "memory", 88, "蓝色轿车停在地下二层 B17 车位。", "confirmed"),
        row("gift", "voice", 50, "给小禾准备的生日礼物是木质八音盒。"),
        row("store", "memory", 15, "备用钥匙放在玄关抽屉的红色信封里。", "confirmed"),
        row("vet", "diary", 34, "小猫在松林宠物医院接种了第二针疫苗。"),
        row("bike", "task", 9, "自行车后轮漏气，需要去维修店补胎。", "open", due=DAY + dt.timedelta(days=3)),
        row("panda", "voice", 81, "动物园里最喜欢的是大熊猫。"),
        row("run", "diary", 9, "今早跑步五公里，绕河堤跑了两圈。"),
        row("birth", "memory", 280, "小禾的生日在十月三日。", "confirmed"),
        row("train", "voice", 32, "高铁改签以后是周三下午三点从东站出发。"),
        row("work", "diary", 16, "显示器花屏，换线后恢复正常。"),
        row("key", "voice", 38, "钢琴有一个键按下去不响。"),
        row("meal", "diary", 25, "昨天午饭吃番茄鸡蛋面，下午去了博物馆。"),
        row("taxi", "memory", 82, "机场接送找远山车队。"),
        row("room", "memory", 107, "展厅门口的海报印刷编号是 PZ-603。"),
        row("receipt", "task", 6, "报销单还差两张打车小票。", "open", due=DAY + dt.timedelta(days=2)),
        row("water", "voice", 19, "家里的净水器需要换滤芯了。"),
        row("phone", "diary", 12, "手机充不进电，接口清理后正常。"),
        row("tea", "memory", 22, "茶叶存放在厨房的密封铁盒里。"),
        row("rain", "voice", 82, "下雨带伞，记得关阳台窗户。"),
        row("shop", "diary", 95, "超市买了咖啡豆和酸奶。"),
        row("concert", "task", 100, "周五音乐会的票已退。", "cancelled"),
        row("other", "voice", 56, "老城广场的火锅店已经停业。"),
    ]
    return {r.key: r for r in data}


# Desired top source and optional scope. Empty expected key means abstain.
CASES = [
    ("火锅", "other", {}),
    ("麻食", "dish", {}),
    ("PZ-603", "room", {}),
    ("B17", "car", {}),
    ("借阅卡", "books", {}),
    ("白鹭项目样品报价", "budget", {}),
    ("花生酱", "menu", {}),
    ("松林宠物医院", "vet", {}),
    ("十月三日", "birth", {}),
    ("净水器滤芯", "water", {}),
    ("晚上吃什么", "dish", {}),
    ("上次出差睡在哪家酒店", "trip", {}),
    ("需要忌口的坚果", "menu", {}),
    ("汽车在哪里停放", "car", {}),
    ("家里有没有多余的门锁钥匙", "store", {}),
    ("带猫打预防针的地方", "vet", {}),
    ("单车轮胎需要修理", "bike", {}),
    ("送给小禾的生辰贺礼是什么", "gift", {}),
    ("爷爷的血压用药去哪拿", "pills", {}),
    ("我最近的运动距离", "run", {}),
    ("动车新的发车时间", "train", {}),
    ("屏幕显示异常怎么解决的", "work", {}),
    ("手机电池没法充电怎么办", "phone", {}),
    ("上次想吃的陕西面食", "dish", {}),
    ("去哪里归还借来的读物", "books", {}),
    ("云雀包装花费上限", "cost", {}),
    ("扎帐篷的计划", "camp", {}),
    ("白鹭项目", "invoice", dict(status="open", due=True, start=DAY, end=DAY + dt.timedelta(days=1))),
    ("火锅", "hot", dict(history=True, start=DAY)),
    ("露营", "idea", dict(status="tentative")),
    ("午饭", "meal", dict(start=DAY - dt.timedelta(days=1), end=DAY)),
    ("还书", "books", dict(status="open")),
    ("海王星轨道周期", "", {}),
    ("护照的有效期", "", {}),
    ("体检报告胆固醇", "", {}),
    ("潜水证号", "", {}),
    ("去南极的航班", "", {}),
    ("电脑内存条序列号", "", {}),
    ("有没有签过房屋租赁合同", "", {}),
    ("摄影镜头的光圈", "", {}),
    ("火锅", "", dict(start=DAY)),
    ("火锅", "", dict(status="done")),
    ("飞机驾照", "", {}),
    ("股票持仓数量", "", {}),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, help="Directory with the two verified ONNX assets")
    parser.add_argument("--query", help="Try a query over fictional records only")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    rows = fixtures()
    reads = []

    def read(scope, key):
        if scope.owner == PUBLIC.owner and rows[key].kind in scope.kinds:
            reads.append(key)
            return rows[key]

    encoder = LocalEncoder(args.model) if args.model else None
    index = Index(PUBLIC.owner, read, encoder)
    index.ingest(PUBLIC, rows.values())
    if args.query:
        print(grounded_reply(index.search(PUBLIC, args.query)))
        return
    print(f"synthetic rows={len(rows)}, cases={len(CASES)}")
    for mode in ["lexical", "semantic", "hybrid"] if encoder else ["lexical"]:
        positive = first = top3 = negative = abstain = maximum = 0
        ms = []
        for q, expected, opts in CASES:
            reads.clear()
            start = time.perf_counter()
            found = index.search(PUBLIC, q, mode=mode, **opts)
            ms.append((time.perf_counter() - start) * 1000)
            maximum = max(maximum, len(reads))
            keys = [item.record.key for item in found]
            if expected:
                positive += 1
                first += keys[:1] == [expected]
                top3 += expected in keys
            else:
                negative += 1
                abstain += not keys
            if args.verbose and (keys or [""])[0] != expected:
                print(f"  {q}: {expected or '-'} -> {keys}")
        print(
            f"{mode}: top1={first}/{positive}, top3={top3}/{positive}, abstain={abstain}/{negative}, "
            f"median={statistics.median(ms):.1f}ms, max_reads={maximum}"
        )
    index.close()


if __name__ == "__main__":
    main()
