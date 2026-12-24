"""Second, fixed set of fictional questions. No network or private files."""

import argparse
import math
import itertools
import random
import statistics
import time

from hybrid_demo import DAY, NOW, PUBLIC, fixtures
from hybrid_memory import Index, LocalEncoder, Record, Session

QUESTIONS = [
    ("东站出发", "train"),
    ("木质八音盒", "gift"),
    ("东西寄给财务的白鹭发票", "invoice"),
    ("还没归还的书在哪儿借的", "books"),
    ("我上次跑了多远", "run"),
    ("汽车的停车位置", "car"),
    ("家中哪儿搁着另一把钥匙", "store"),
    ("爷爷需要到哪儿领药", "pills"),
    ("过夜的旅店环境怎么样", "trip"),
    ("给宠物打针的诊所", "vet"),
    ("可以联系谁去接机", "taxi"),
    ("安排去吃的那种西北小吃", "dish"),
    ("我要修自行车的哪个部件", "bike"),
    ("喝咖啡的口味", "sweet"),
    ("哪份项目合同已经交给法务处理", "past"),
    ("云雀项目预算", "cost"),
    ("上次在什么地方存茶", "tea"),
    ("答应买给小禾的礼物", "gift"),
    ("音乐会退票", "concert"),
    ("饮水过滤设备要换什么", "water"),
    ("谁给我装了宽带", ""),
    ("B18", ""),
    ("PZ-604", ""),
    ("办理签证的领事馆", ""),
    ("手表保修期", ""),
    ("有没有买房的合同", ""),
    ("出国旅行的保险费用", ""),
    ("社保卡丢在哪里", ""),
    ("门诊挂号的医生姓名", ""),
    ("轮船的开船时间", ""),
]


def background(count):
    dimensions = [
        ("青石", "白塔", "星海", "松枝", "金桔", "蓝山", "江湾", "春柳", "古桥", "明湖"),
        ("书店", "体育馆", "展台", "菜市场", "公园", "咖啡店", "剧场", "码头", "工厂", "实验室"),
        ("灯具", "音响", "窗帘", "雨棚", "地毯", "沙发", "衣架", "电梯", "传单", "纸箱"),
        ("采购清单已更新", "颜色改成了深灰", "今天清点完毕", "周末再送货", "交由仓库代收"),
    ]
    pool = list(itertools.product(*dimensions))
    random.Random(31).shuffle(pool)
    for i, (area, place, subject, action) in enumerate(pool[:count]):
        yield Record(f"bg-{i}", "diary", DAY.replace(year=2031), f"{area}{place}的{subject}{action}。")


# Frozen after tuning. Extra fictional sources and queries are evaluated separately.
def blind_records():
    return [
        Record("scarf", "voice", NOW, "围巾落在了游泳馆更衣室，前台说会代为保管。"),
        Record("tickets", "diary", NOW, "戏剧节的入场券放在了黑色双肩包侧袋。"),
        Record("clock", "memory", NOW, "家里的挂钟用五号电池。"),
        Record("router", "diary", NOW, "上周换了无线路由器以后，卧室信号终于正常了。"),
        Record("dinner", "voice", NOW, "小乔来家吃饭要做素菜，她不吃肉。"),
        Record("gym", "task", NOW, "周日骑行活动要带头盔和手套。", "open", due=DAY.replace(day=19)),
        Record("blossom", "diary", NOW, "海棠花开了，周六去滨江花园拍照。"),
        Record("rehearsal", "voice", NOW, "合唱团排练地点更换为科技馆三楼小礼堂。"),
        Record("travel", "memory", NOW, "桃源古镇的观光车票可以在南门购买。"),
        Record("cinema", "task", NOW, "记得退掉周六的电影票。", "open", due=DAY.replace(day=17)),
        Record("stamp", "diary", NOW, "寄给远航公司的样册快递单号是 ZX-8257。"),
        Record("charge", "memory", NOW, "无线耳机的充电仓在书桌左侧第二格。"),
        Record("rent", "task", NOW, "月底以前要续租仓库，还没签字。", "open", due=DAY.replace(day=30)),
        Record("neighbour", "voice", NOW, "楼上的阿北代收了洗衣液的包裹。"),
        Record("blender", "diary", NOW, "料理机发出异响，客服说等周二上门检修。"),
        Record("notebook", "memory", NOW, "绘画课用的速写本在客厅茶几下。"),
    ]


BLIND = [
    ("游完泳忘记拿的东西", "scarf"),
    ("戏剧节的票在哪个包", "tickets"),
    ("墙上的钟该换哪种电池", "clock"),
    ("卧室网络是怎么修好的", "router"),
    ("小乔饮食要注意什么", "dinner"),
    ("周日参加骑车活动带什么装备", "gym"),
    ("赏花拍照去哪儿", "blossom"),
    ("唱歌练习的新地址", "rehearsal"),
    ("桃源古镇在哪买车票", "travel"),
    ("电影票需要做什么", "cinema"),
    ("ZX-8257", "stamp"),
    ("蓝牙耳机盒放哪了", "charge"),
    ("还有什么地方要续租", "rent"),
    ("谁帮我签收了洗衣液", "neighbour"),
    ("厨房电器什么时候来修", "blender"),
    ("画画的本子放哪", "notebook"),
    ("ZX-8258", ""),
    ("有没有买别墅的合同", ""),
    ("戏剧节的门票多少钱", ""),
    ("合唱团指挥叫什么名字", ""),
    ("宠物医院的营业时间", ""),
    ("画画老师姓什么", ""),
    ("信用卡还款日期", ""),
    ("小乔的手机号码", ""),
    ("学校校车站点", ""),
    ("游泳馆的水温是多少", ""),
    ("无线耳机是什么牌子的", ""),
    ("周末潜水活动的报名费", ""),
]


# Further questions added only after the source-detail checks were frozen.
FINAL = [
    ("小乔不吃什么", "dinner"),
    ("耳机充电盒在哪里", "charge"),
    ("谁收走了我的洗衣液", "neighbour"),
    ("拿药这件事是为谁办的", "pills"),
    ("动物园最喜欢什么动物", "panda"),
    ("白鹭项目样品多少钱", "budget"),
    ("项目合同交给哪个部门", "past"),
    ("小禾生日礼物是什么", "gift"),
    ("科技馆排练场地", "rehearsal"),
    ("那把备用的开门钥匙在哪儿", "store"),
    ("我应该去哪里给车胎打补丁", "bike"),
    ("书桌左侧放了什么", "charge"),
    ("有一台电器发出奇怪声音", "blender"),
    ("速写本收在哪", "notebook"),
    ("搭乘古镇观光车怎么买票", "travel"),
    ("给财务交发票", "invoice"),
    ("ZX-8357", ""),
    ("宠物医院电话是多少", ""),
    ("图书馆几点关门", ""),
    ("充电仓什么颜色", ""),
    ("戏剧节的演出时长", ""),
    ("谁是小禾的班主任", ""),
    ("跑步用了多少分钟", ""),
    ("车位的月租多少钱", ""),
    ("书店经理的邮箱", ""),
    ("蓝色轿车的车牌号", ""),
    ("画画课是哪一天", ""),
    ("火星大气组成", ""),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--extra", type=int, default=1000, choices=range(0, 5001), metavar="0..5000")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--blind", action="store_true", help="Frozen extra sources and unseen questions")
    parser.add_argument(
        "--final", action="store_true", help="Final separate questions on the extended corpus"
    )
    args = parser.parse_args()
    data = fixtures()
    data.update((r.key, r) for r in background(args.extra))
    if args.blind or args.final:
        data.update((r.key, r) for r in blind_records())
    questions = FINAL if args.final else BLIND if args.blind else QUESTIONS
    reads = []

    def reader(scope, key):
        if scope.owner == PUBLIC.owner and data[key].kind in scope.kinds:
            reads.append(key)
            return data[key]

    idx = Index(PUBLIC.owner, reader, LocalEncoder(args.model))
    start = time.perf_counter()
    idx.ingest(PUBLIC, data.values())
    print(f"Indexed {len(data)} simulated records in {time.perf_counter()-start:.2f}s")
    assert idx.ingest(PUBLIC, data.values()) == 0
    print(f"SQLite in-memory pages: {idx.db.execute('PRAGMA page_count').fetchone()[0]}")
    for mode in ("lexical", "semantic", "hybrid"):
        yes = first = top3 = no = abstain = max_reads = 0
        latencies = []
        for q, target in questions:
            reads.clear()
            start = time.perf_counter()
            hits = idx.search(PUBLIC, q, mode=mode)
            latencies.append((time.perf_counter() - start) * 1000)
            ks = [hit.record.key for hit in hits]
            if target:
                yes += 1
                first += ks[:1] == [target]
                top3 += target in ks
            else:
                no += 1
                abstain += not ks
            max_reads = max(max_reads, len(reads))
            if args.verbose and (ks or [""])[0] != target:
                print(f"  {q}: {target or '-'} -> {ks}")
        print(
            f"{mode}: top1={first}/{yes}, top3={top3}/{yes}, abstain={abstain}/{no}, "
            f"median={statistics.median(latencies):.1f}ms p95={sorted(latencies)[math.ceil(0.95*len(latencies))-1]:.1f}ms max_reads={max_reads}"
        )
    chat = Session(idx, PUBLIC)
    for q in ["晚上吃什么", "我刚才什么时候说的", "最早呢", "今天还有哪些待办", "昨天午饭"]:
        print(q, chat.ask(q, NOW))
    idx.close()


if __name__ == "__main__":
    main()
