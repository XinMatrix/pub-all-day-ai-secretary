"""Blind-2: a frozen, never-seen fictional corpus for the hybrid-memory line.

All names, dates, places, amounts and records below are invented for this file.
No real archive, network, paid API, microphone or serial port is used; the local
embedding model is optional and only read from SECRETARY_HYBRID_TEST_MODEL (or
--model). The corpus and the 86 questions were written and frozen before the
first run; they are not generated from the previous demo fixtures, and the
thresholds/settings under test are the existing defaults of
``hybrid_memory.Index`` (minimum=0.525, limit=3, hybrid default).

Three synthetic "devices", each with its own owner and kind scope:
  * homepad  (owner blind2-homepad-07)  diary / memory / task
  * workbook (owner blind2-workbook-19) diary / memory / task
  * pocket   (owner blind2-pocket-44)   voice / task

The source snapshot is fixed here: 54 initial records and 8 later records
(some are corrections in a series, some are tombstones), with 3 additional
keys revoked.  The benchmark builds, per device:
  * an in-memory ``hybrid_memory.Index`` from the final authorised source
    (revoked keys are not in its authorised snapshot; deleted records are
    present as tombstones, as in the incremental state), and
  * an ``IncrementalIndex`` whose first sync sees the initial snapshot and is
    then updated in place with the later records while passing the final
    authorised key set (so the revoked keys are revoked, not silently omitted).

It compares lexical / semantic / hybrid on the same 86 cases, reports hit
rates, refusal, wrong recalls, latency and reader (raw-source dereference)
counts, and repeats the cases on the incremental index to report answer
consistency and latency.  This is a single frozen-run evaluation with synthetic
data: it is not a validation against real personal archives and it is not a
re-run after tuning.

Run (PowerShell, from the repository root):
  $env:SECRETARY_HYBRID_TEST_MODEL = "<model-dir>"
  & '<python>' -B -X utf8 phone/hybrid_blind2.py --verbose
Without the environment variable only lexical mode is run and the output says
so.  ``--validate`` only checks the frozen corpus structure; it does not search.
"""

from __future__ import annotations

import argparse
import datetime as dt
import math
import os
import re
import statistics
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from hybrid_incremental import IncrementalIndex
from hybrid_memory import KINDS, STATES, Index, LocalEncoder, Record, Scope

# -- frozen fictional clock, devices and scopes -------------------------------

NOW = dt.datetime(2032, 10, 20, 20, 0)
DAY = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
DAY21 = DAY + dt.timedelta(days=1)
DAY22 = DAY + dt.timedelta(days=2)


@dataclass(frozen=True)
class Device:
    name: str
    owner: str
    kinds: frozenset[str]

    def scope(self):
        return Scope(self.owner, self.kinds)


HOMEPAD = Device("homepad", "blind2-homepad-07", frozenset({"diary", "memory", "task"}))
WORKBOOK = Device("workbook", "blind2-workbook-19", frozenset({"diary", "memory", "task"}))
POCKET = Device("pocket", "blind2-pocket-44", frozenset({"voice", "task"}))
DEVICES = {d.name: d for d in (HOMEPAD, WORKBOOK, POCKET)}

# Keys removed from the authorised set after the initial sync.  They still
# physically exist in the caller's source mapping, but the index must revoke
# them, wipe their FTS/vector data and never dereference them again.
REVOKED = {
    "homepad": frozenset({"t-insurance"}),
    "workbook": frozenset({"l-bonus"}),
    "pocket": frozenset({"p-parking"}),
}


def R(key, kind, at, text, state="observed", revision=1, series="", tags="", due=None):
    """Shorthand for a frozen Record with keyword-only semantics."""
    return Record(
        key=key, kind=kind, at=at, text=text, state=state, revision=revision, series=series, tags=tags, due=due
    )


# -- frozen initial snapshot (revision 1) -------------------------------------


def initial_records():
    homepad = [
        R(
            "t-herb", "memory", dt.datetime(2032, 10, 11, 9, 20),
            "厨房窗台那盆薄荷要隔两天浇一次水，东边那盆少浇一点。",
            "confirmed", series="plant/mint", tags="薄荷 浇水 绿植",
        ),
        R(
            "t-wifi", "memory", dt.datetime(2032, 10, 14, 19, 5),
            "书房的旧路由器改名叫云杉，管理密码写在路由器底部的贴纸上。",
            "confirmed", tags="路由器 书房",
        ),
        R(
            "t-renter", "task", dt.datetime(2032, 10, 12, 8, 30),
            "把次卧的租赁合同扫描件发给房东乔先生。",
            "open", due=dt.datetime(2032, 10, 23, 10, 0), tags="租赁 合同 房东",
        ),
        R(
            "t-dentist", "diary", dt.datetime(2032, 10, 10, 15, 0),
            "带团子去青石路宠物诊所打疫苗，医生说明年一月九日再打下一针。",
            tags="团子 疫苗 宠物诊所",
        ),
        R(
            "t-plant", "memory", dt.datetime(2032, 10, 8, 7, 40),
            "妈妈对百合花粉过敏，家里不要摆百合。",
            "confirmed", tags="过敏 百合 妈妈",
        ),
        R(
            "t-bike", "task", dt.datetime(2032, 10, 13, 18, 10),
            "去老街口的修车摊给自行车换刹车片。",
            "open", due=dt.datetime(2032, 10, 22, 18, 0), tags="自行车 刹车片 维修",
        ),
        R(
            "t-passport", "memory", dt.datetime(2032, 10, 1, 10, 15),
            "护照放在卧室衣柜最上层的蓝色文件袋里。",
            "confirmed", tags="护照 文件袋",
        ),
        R(
            "t-camp", "diary", dt.datetime(2032, 10, 5, 21, 0),
            "月底想带团子去松针谷露营，帐篷先跟老聂借着。",
            "tentative", series="outing/songzhen", tags="露营 帐篷 松针谷",
        ),
        R(
            "t-coat", "memory", dt.datetime(2032, 10, 16, 20, 30),
            "栗子的驱虫滴剂放在玄关柜第二层，标签朝外的那瓶。",
            "confirmed", tags="栗子 驱虫 玄关",
        ),
        R(
            "t-sugar", "memory", dt.datetime(2032, 10, 6, 11, 0),
            "爸爸的血糖仪试纸快用完了，要买 GS-720 这个型号。",
            "confirmed", tags="血糖仪 试纸 型号",
        ),
        R(
            "t-gift", "task", dt.datetime(2032, 10, 15, 13, 0),
            "给阿棠准备生日礼物，她说想要一套水彩颜料。",
            "open", due=dt.datetime(2032, 11, 2, 12, 0), tags="阿棠 生日礼物 水彩",
        ),
        R(
            "t-swim", "diary", dt.datetime(2032, 10, 4, 19, 0),
            "每周五晚上在河湾游泳馆上游泳课，教练姓沈。",
            tags="游泳课 河湾",
        ),
        R(
            "t-insurance", "memory", dt.datetime(2032, 10, 4, 9, 30),
            "车险续保的报价是三千二百元，业务员说这个月内有效。",
            "confirmed", tags="车险 续保 报价",
        ),
        R(
            "t-fee", "memory", dt.datetime(2032, 10, 9, 14, 0),
            "电费户号是 0631948，可以在楼下便利店缴费。",
            "confirmed", tags="电费 户号",
        ),
        R(
            "t-ear", "diary", dt.datetime(2032, 10, 19, 17, 45),
            "团子洗完澡以后一直挠耳朵，我怀疑是耳螨，明天带它去青石路宠物诊所看看。",
            tags="团子 耳螨 宠物诊所",
        ),
        R(
            "t-overdue", "task", dt.datetime(2032, 10, 4, 9, 0),
            "把阳台的旧花盆搬到楼下回收点。",
            "open", due=dt.datetime(2032, 10, 10, 18, 0), tags="花盆 回收",
        ),
        R(
            "t-towel", "diary", dt.datetime(2032, 10, 2, 16, 20),
            "浴室的毛巾架松了，拧紧螺丝后不再晃。",
            tags="毛巾架 浴室",
        ),
        R(
            "t-shoe", "memory", dt.datetime(2032, 10, 3, 10, 0),
            "跑鞋刷完要阴干，不能放在暖气片旁边。",
            "confirmed", tags="跑鞋 保养",
        ),
        R(
            "t-battery", "memory", dt.datetime(2032, 10, 2, 9, 30),
            "客厅挂钟的电池是七号，遥控器用的是五号。",
            "confirmed", tags="电池 挂钟",
        ),
    ]
    workbook = [
        R(
            "l-qiaomu", "diary", dt.datetime(2032, 10, 12, 10, 0),
            "青禾出版社的校样要在十月二十二日前寄回，联系人姓骆。",
            tags="青禾出版社 校样 联系人",
        ),
        R(
            "l-trip-old", "memory", dt.datetime(2032, 10, 11, 8, 0),
            "十月二十一日去临川出差，打算坐早上七点的班车。",
            "confirmed", series="trip/linchuan", tags="临川 出差 班车",
        ),
        R(
            "l-conference", "diary", dt.datetime(2032, 10, 9, 11, 20),
            "报名了十月二十四日的青禾阅读节，需要交一份讲稿。",
            series="event/readfest", tags="青禾阅读节 讲稿",
        ),
        R(
            "l-rent", "task", dt.datetime(2032, 10, 13, 9, 15),
            "月底前把工作室的续租意向书回复给物业。",
            "open", due=dt.datetime(2032, 10, 28, 17, 0), tags="工作室 续租 物业",
        ),
        R(
            "l-broadband", "memory", dt.datetime(2032, 10, 8, 15, 30),
            "工作室的宽带续费是每年一千二百元，账单发到财务邮箱。",
            "confirmed", tags="宽带 续费 财务",
        ),
        R(
            "l-coffee", "memory", dt.datetime(2032, 10, 7, 10, 40),
            "会议室的全自动咖啡机用的咖啡豆是深烘的曼特宁，采购在楼下咖啡仓。",
            "confirmed", tags="咖啡机 咖啡豆 会议室",
        ),
        R(
            "l-note", "memory", dt.datetime(2032, 10, 7, 16, 0),
            "项目复盘会定在每周四上午十点，会议室是六楼的白桦厅。",
            "confirmed", tags="复盘会 会议室",
        ),
        R(
            "l-expo", "memory", dt.datetime(2032, 10, 2, 14, 0),
            "十月三十日去参加行业展会，展位号是 B4-27。",
            "confirmed", tags="展会 展位号",
        ),
        R(
            "l-bonus", "memory", dt.datetime(2032, 10, 5, 9, 0),
            "年终奖的初步方案是分两笔发，十二月和三月各发一半。",
            "confirmed", tags="年终奖 发放",
        ),
        R(
            "l-mould", "diary", dt.datetime(2032, 10, 13, 17, 10),
            "窗边的墙纸翘起了一角，下面长了一小片霉斑，得买除湿盒。",
            tags="墙纸 霉斑 除湿",
        ),
        R(
            "l-printer", "diary", dt.datetime(2032, 10, 17, 15, 25),
            "三楼打印机卡纸，维修师傅清理了进纸轮，又把纸盒里卷角的纸拿了出来。",
            tags="打印机 卡纸 维修",
        ),
        R(
            "l-zhoun-bake", "memory", dt.datetime(2032, 10, 10, 18, 0),
            "烘焙课的周宁老师说，原本周三晚上的课改到周四晚上七点，地点在三楼靠窗的教室。",
            "confirmed", tags="周宁 烘焙课",
        ),
        R(
            "l-zhoun-badminton", "diary", dt.datetime(2032, 10, 11, 20, 10),
            "羽毛球教练周宁把周六上午的训练改到周日九点半，地点在旧粮仓球馆。",
            tags="周宁 羽毛球 训练",
        ),
        R(
            "l-ink", "memory", dt.datetime(2032, 10, 14, 11, 30),
            "给打印机加的墨盒型号是 CF-218，备用的两盒在文件柜左边抽屉。",
            "confirmed", tags="打印机 墨盒 型号",
        ),
        R(
            "l-desk", "task", dt.datetime(2032, 10, 15, 9, 30),
            "把工作室的消防检查登记表贴到门口公告栏。",
            "open", due=dt.datetime(2032, 10, 30, 12, 0), tags="工作室 消防 登记表",
        ),
        R(
            "l-chair", "diary", dt.datetime(2032, 10, 6, 13, 0),
            "会议室的转椅轮子掉了一个，前台说已经报修。",
            tags="会议室 转椅 报修",
        ),
        R(
            "l-taskdone", "task", dt.datetime(2032, 10, 9, 8, 0),
            "把季度采购清单交给财务。",
            "done", due=dt.datetime(2032, 10, 16, 18, 0), tags="采购 财务",
        ),
        R(
            "l-visit", "memory", dt.datetime(2032, 10, 16, 10, 20),
            "客户来访登记在前台，访客证用完后要还给保安。",
            "confirmed", tags="访客 前台",
        ),
        R(
            "l-discount", "diary", dt.datetime(2032, 10, 18, 9, 40),
            "楼下打印店复印单面每页三毛，双面五毛。",
            tags="打印店 复印 价格",
        ),
    ]
    pocket = [
        R(
            "p-vet", "voice", dt.datetime(2032, 10, 18, 8, 32),
            "团子今天去青石路宠物诊所复查，耳螨好多了，下周六再滴一次药。",
            tags="团子 耳螨 复查",
        ),
        R(
            "p-meal-old", "voice", dt.datetime(2032, 10, 16, 19, 40),
            "明天晚上跟阿棠约了去吃砂锅粥，七点在清江路那家潮汕店。",
            "confirmed", series="meal/atang", tags="阿棠 砂锅粥 晚餐",
        ),
        R(
            "p-market", "voice", dt.datetime(2032, 10, 17, 10, 15),
            "楼下青柠生鲜周末会员日，鸡蛋每人限购两盒。",
            tags="鸡蛋 会员日 生鲜",
        ),
        R(
            "p-plumber", "voice", dt.datetime(2032, 10, 19, 11, 20),
            "卫生间地漏堵了，找师傅疏通花了八十元，以后别往下水道倒头发。",
            tags="地漏 疏通 卫生间",
        ),
        R(
            "p-water", "task", dt.datetime(2032, 10, 18, 20, 0),
            "去物业交第三季度的水费。",
            "open", due=dt.datetime(2032, 10, 21, 9, 30), tags="水费 物业",
        ),
        R(
            "p-recycle", "task", dt.datetime(2032, 10, 5, 9, 0),
            "把阳台的旧花盆搬到楼下回收点。",
            "open", due=dt.datetime(2032, 10, 10, 18, 0), tags="花盆 回收",
        ),
        R(
            "p-pottery", "voice", dt.datetime(2032, 10, 13, 16, 30),
            "周四晚上的陶艺体验课取消了，店家用微信退回了押金。",
            "cancelled", tags="陶艺体验课 押金",
        ),
        R(
            "p-class", "voice", dt.datetime(2032, 10, 9, 18, 0),
            "周四晚上七点的陶笛课，在文化馆二楼。",
            tags="陶笛课 文化馆",
        ),
        R(
            "p-parking", "voice", dt.datetime(2032, 10, 11, 9, 20),
            "车停在新城广场地下三层的 C 区 218 号车位。",
            tags="停车 车位 新城广场",
        ),
        R(
            "p-membership", "voice", dt.datetime(2032, 10, 7, 19, 0),
            "健身房的年卡十月三十一日到期，续费要一千六百元。",
            tags="健身房 年卡 续费",
        ),
        R(
            "p-delivery", "voice", dt.datetime(2032, 10, 16, 14, 10),
            "快递员把包裹放进了南门丰巢柜，取件码是 4198。",
            tags="快递 丰巢柜 取件码",
        ),
        R(
            "p-friend", "voice", dt.datetime(2032, 10, 15, 21, 10),
            "岑野说他下周去青海湖骑行，问我要不要一起。",
            tags="岑野 骑行 青海湖",
        ),
        R(
            "p-train", "voice", dt.datetime(2032, 10, 14, 8, 5),
            "可能下个月去苏州看园林，还没订票。",
            "tentative", tags="苏州 园林 订票",
        ),
        R(
            "p-birthday", "voice", dt.datetime(2032, 10, 6, 20, 30),
            "岑野的生日是十一月十二日，他提过想要一个陶土花瓶。",
            tags="岑野 生日",
        ),
        R(
            "p-laundry", "voice", dt.datetime(2032, 10, 12, 17, 0),
            "楼下洗衣店的羽绒服洗护一次四十五元，取衣凭条别弄丢。",
            tags="洗衣店 羽绒服 洗护",
        ),
        R(
            "p-petfood", "voice", dt.datetime(2032, 10, 10, 13, 20),
            "栗子的猫粮快吃完了，周末去青柠生鲜旁边的宠物店买。",
            tags="栗子 猫粮 宠物店",
        ),
    ]
    return {"homepad": homepad, "workbook": workbook, "pocket": pocket}


# -- frozen later records: cross-day corrections and tombstones ---------------


def update_records():
    homepad = [
        R(
            "t-herb2", "diary", dt.datetime(2032, 10, 13, 7, 50),
            "那盆薄荷其实三天浇一次更稳，西边阳台的不用管。",
            series="plant/mint", tags="薄荷 浇水 绿植",
        ),
        R(
            "t-trip-cancel", "diary", dt.datetime(2032, 10, 17, 8, 5),
            "松针谷的露营取消了，周末有暴雨，帐篷也不用跟老聂借了。",
            "cancelled", series="outing/songzhen", tags="露营 取消 松针谷",
        ),
        R(
            "t-swim", "diary", dt.datetime(2032, 10, 18, 12, 0), "",
            "deleted", revision=2,
        ),
    ]
    workbook = [
        R(
            "l-trip-new", "diary", dt.datetime(2032, 10, 15, 16, 40),
            "临川出差改到十月二十六日，坐下午两点十分的高铁，从北站出发。",
            series="trip/linchuan", tags="临川 出差 高铁",
        ),
        R(
            "l-conference-cancel", "diary", dt.datetime(2032, 10, 19, 8, 30),
            "青禾阅读节不去了，讲稿也不用写，报名费下周退。",
            "cancelled", series="event/readfest", tags="青禾阅读节 取消",
        ),
        R(
            "l-expo", "memory", dt.datetime(2032, 10, 18, 9, 0), "",
            "deleted", revision=2,
        ),
    ]
    pocket = [
        R(
            "p-meal-new", "voice", dt.datetime(2032, 10, 17, 21, 10),
            "阿棠临时加班，砂锅粥改到十月十九日晚上八点，还是清江路那家。",
            "confirmed", series="meal/atang", tags="阿棠 砂锅粥 晚餐",
        ),
        R(
            "p-class", "voice", dt.datetime(2032, 10, 19, 20, 0), "",
            "deleted", revision=2,
        ),
    ]
    return {"homepad": homepad, "workbook": workbook, "pocket": pocket}


# -- frozen questions, fixed before the first run -----------------------------
#
# Device, query, expected key (None means "must refuse / return nothing"),
# extra search options (an optional "kinds" narrows the allowed scope), tags.
# The defaults (lexical/semantic/hybrid, minimum=0.525, limit=3) are unchanged
# from hybrid_memory.Index.  Tags are for reporting coverage, not for scoring.


@dataclass(frozen=True)
class Case:
    device: str
    query: str
    expected: str | None
    options: dict = field(default_factory=dict)
    tags: tuple[str, ...] = ()


CASES = [
    # ---- homepad: answers (15) ----
    Case("homepad", "厨房的薄荷多久浇一次水", "t-herb2", tags=("correction", "cross_day", "detail_duration")),
    Case("homepad", "薄荷东边那盆怎么浇水", "t-herb", {"history": True}, ("history", "correction")),
    Case("homepad", "书房的旧路由器叫什么名字", "t-wifi", tags=("detail_name",)),
    Case("homepad", "把次卧的租赁合同扫描件发给谁", "t-renter", tags=("task",)),
    Case("homepad", "团子下一次打疫苗是哪一天", "t-dentist", tags=("detail_date",)),
    Case("homepad", "妈妈对什么花粉过敏", "t-plant", tags=("memory",)),
    Case("homepad", "自行车刹车片要去哪里换", "t-bike", tags=("task",)),
    Case("homepad", "松针谷的露营还去吗", "t-trip-cancel", tags=("correction", "cross_day", "cancelled")),
    Case("homepad", "栗子的驱虫滴剂放在哪", "t-coat", tags=("memory",)),
    Case("homepad", "爸爸的血糖仪试纸要买什么型号", "t-sugar", tags=("model_code",)),
    Case("homepad", "团子洗完澡为什么一直挠耳朵", "t-ear", tags=("semantic",)),
    Case("homepad", "电费户号是多少", "t-fee", tags=("memory",)),
    Case("homepad", "", "t-trip-cancel", {"status": "cancelled"}, ("metadata", "cancelled")),
    Case("homepad", "", "t-overdue", {"due": True, "status": "open", "limit": 5}, ("metadata", "task", "overdue")),
    Case("homepad", "给阿棠的生日礼物准备送什么", "t-gift", tags=("task",)),
    # ---- workbook: answers (17) ----
    Case("workbook", "青禾出版社的校样要在哪天之前寄回", "l-qiaomu", tags=("detail_date",)),
    Case("workbook", "青禾出版社的校样联系人姓什么", "l-qiaomu", tags=("detail_name",)),
    Case("workbook", "临川出差改到什么时候", "l-trip-new", tags=("correction", "cross_day")),
    Case("workbook", "原来坐哪趟班车去临川出差", "l-trip-old", {"history": True}, ("history", "correction")),
    Case("workbook", "青禾阅读节还去吗", "l-conference-cancel", tags=("correction", "cross_day", "cancelled")),
    Case("workbook", "工作室续租的意向书要回复给谁", "l-rent", tags=("task",)),
    Case("workbook", "工作室宽带续费多少钱", "l-broadband", tags=("detail_price",)),
    Case("workbook", "会议室咖啡机用的什么咖啡豆", "l-coffee", tags=("memory",)),
    Case("workbook", "每周四的项目复盘会在哪间会议室", "l-note", tags=("memory",)),
    Case("workbook", "窗边墙纸下面的霉斑要买什么", "l-mould", tags=("semantic",)),
    Case("workbook", "三楼打印机卡纸是怎么修好的", "l-printer", tags=("semantic",)),
    Case("workbook", "烘焙课周宁老师把课改到哪天", "l-zhoun-bake", tags=("same_name", "detail_date")),
    Case("workbook", "羽毛球教练周宁把训练改到几点", "l-zhoun-badminton", tags=("same_name",)),
    Case("workbook", "打印机备用墨盒是什么型号", "l-ink", tags=("model_code",)),
    Case("workbook", "", "l-conference-cancel", {"status": "cancelled"}, ("metadata", "cancelled")),
    Case("workbook", "", "l-rent", {"due": True, "status": "open", "limit": 5}, ("metadata", "task")),
    Case("workbook", "", "l-taskdone", {"status": "done"}, ("metadata", "task", "done")),
    # ---- pocket: answers (15) ----
    Case("pocket", "团子耳螨复查结果怎么样", "p-vet", tags=("semantic",)),
    Case("pocket", "和阿棠吃砂锅粥是哪一天", "p-meal-new", tags=("correction", "cross_day", "detail_date")),
    Case("pocket", "周末鸡蛋限购几盒", "p-market", tags=("voice",)),
    Case("pocket", "卫生间疏通地漏花了多少钱", "p-plumber", tags=("detail_price",)),
    Case("pocket", "健身房续费要多少钱", "p-membership", tags=("detail_price",)),
    Case("pocket", "南门丰巢柜的取件码是多少", "p-delivery", tags=("voice",)),
    Case("pocket", "取件码 4198", "p-delivery", tags=("code",)),
    Case("pocket", "岑野下周去哪儿骑行", "p-friend", tags=("voice",)),
    Case("pocket", "去苏州看园林订票了吗", "p-train", tags=("tentative",)),
    Case("pocket", "岑野的生日是哪天", "p-birthday", tags=("detail_date",)),
    Case("pocket", "栗子的猫粮去哪个店买", "p-petfood", tags=("semantic",)),
    Case("pocket", "周四的陶艺体验课押金退了吗", "p-pottery", tags=("cancelled",)),
    Case("pocket", "", "p-water", {"due": True, "status": "open", "start": DAY21, "end": DAY22}, ("metadata", "task")),
    Case("pocket", "", "p-recycle", {"due": True, "status": "open", "limit": 5}, ("metadata", "task", "overdue")),
    Case("pocket", "", "p-pottery", {"status": "cancelled"}, ("metadata", "cancelled")),
    # ---- homepad: should refuse (16) ----
    Case("homepad", "车险续保报价多少", None, tags=("revoked",)),
    Case("homepad", "河湾游泳馆的游泳课", None, tags=("deleted",)),
    Case("homepad", "阿棠的生日是哪一天", None, tags=("detail_gap",)),
    Case("homepad", "次卧租赁合同的房东电话是多少", None, tags=("detail_gap",)),
    Case("homepad", "松针谷露营的帐篷租金花了多少钱", None, tags=("detail_gap", "cancelled")),
    Case("homepad", "栗子的驱虫滴剂是什么牌子", None, tags=("detail_gap",)),
    Case("homepad", "青石路宠物诊所几点开门", None, tags=("detail_gap",)),
    Case("homepad", "自行车牌照号是多少", None, tags=("detail_gap",)),
    Case("homepad", "海边民宿的预订确认号", None, tags=("absent",)),
    Case("homepad", "妈妈是什么血型", None, tags=("absent",)),
    Case("homepad", "阿棠的生日礼物花了多少钱", None, tags=("detail_gap",)),
    Case("homepad", "", None, {"status": "done"}, ("metadata", "done")),
    Case("homepad", "烘焙课周宁老师把课改到哪天", None, tags=("isolation", "same_name")),
    Case("homepad", "砂锅粥改到什么时候", None, tags=("isolation", "correction")),
    Case("homepad", "", None, {"due": True, "status": "open", "start": DAY21, "end": DAY22}, ("isolation", "metadata", "task")),
    Case("homepad", "团子下一次打疫苗是哪一天", None, {"kinds": ("task",)}, ("isolation", "kind_scope")),
    # ---- workbook: should refuse (11) ----
    Case("workbook", "周宁的电话号码是多少", None, tags=("detail_gap", "same_name")),
    Case("workbook", "旧粮仓球馆的营业时间", None, tags=("detail_gap",)),
    Case("workbook", "青禾阅读节报名费多少钱", None, tags=("detail_gap", "cancelled")),
    Case("workbook", "行业展会的展位号是多少", None, tags=("deleted",)),
    Case("workbook", "年终奖分几笔发", None, tags=("revoked",)),
    Case("workbook", "窗边墙纸下面的霉斑是什么颜色", None, tags=("detail_gap",)),
    Case("workbook", "砂锅粥改到什么时候", None, tags=("isolation",)),
    Case("workbook", "团子下一次打疫苗是哪一天", None, tags=("isolation",)),
    Case("workbook", "临川出差住的是哪家酒店", None, tags=("absent",)),
    Case("workbook", "", None, {"due": True, "status": "open", "start": DAY21, "end": DAY22}, ("isolation", "metadata", "task")),
    Case("workbook", "青禾阅读节报名费是多少", None, {"kinds": ("memory",)}, ("isolation", "kind_scope")),
    # ---- pocket: should refuse (12) ----
    Case("pocket", "陶笛课在哪个教室", None, tags=("deleted",)),
    Case("pocket", "新城广场地下三层停的是几号车位", None, tags=("revoked",)),
    Case("pocket", "阿棠的砂锅粥店叫什么名字", None, tags=("detail_gap",)),
    Case("pocket", "阿棠吃砂锅粥那天停车费花了多少钱", None, tags=("detail_gap",)),
    Case("pocket", "健身房年卡是什么颜色", None, tags=("detail_gap",)),
    Case("pocket", "青石路宠物诊所的电话是多少", None, tags=("detail_gap",)),
    Case("pocket", "栗子的猫粮是什么牌子", None, tags=("detail_gap",)),
    Case("pocket", "薄荷多久浇一次水", None, tags=("isolation",)),
    Case("pocket", "自行车刹车片要去哪里换", None, tags=("isolation",)),
    Case("pocket", "松针谷露营取消了吗", None, tags=("isolation",)),
    Case("pocket", "南门丰巢柜的取件码是多少", None, {"kinds": ("task",)}, ("isolation", "kind_scope")),
    Case("pocket", "", None, {"status": "done"}, ("metadata", "done")),
]

# Series whose later record must sort after the earlier one; checked before running.
EXPECTED_LATER = {
    ("t-herb", "t-herb2"),
    ("t-camp", "t-trip-cancel"),
    ("l-trip-old", "l-trip-new"),
    ("l-conference", "l-conference-cancel"),
    ("p-meal-old", "p-meal-new"),
}
DELETED_KEYS = {"homepad": "t-swim", "workbook": "l-expo", "pocket": "p-class"}


def frozen_state():
    """Return (initial, updates, allowed, current_source, final_records)."""
    initial = initial_records()
    updates = update_records()
    allowed = {}
    source = {}
    final_records = {}
    for name, records in initial.items():
        allowed[name] = ({r.key for r in records} | {r.key for r in updates[name]}) - set(REVOKED[name])
        mapping = {r.key: r for r in records}
        order = [r.key for r in records]
        for r in updates[name]:
            mapping[r.key] = r
            if r.key not in order:
                order.append(r.key)
        source[name] = mapping
        final_records[name] = [mapping[k] for k in order if k in allowed[name]]
    return initial, updates, allowed, source, final_records


def validate_corpus():
    """Static consistency checks only; never calls search or an encoder."""
    initial, updates, allowed, source, final_records = frozen_state()
    keys = set()
    for name, dev in DEVICES.items():
        for r in initial[name] + updates[name]:
            assert re.fullmatch(r"[A-Za-z0-9_-]{1,80}", r.key), r.key
            assert r.kind in dev.kinds, (name, r.key, r.kind)
            assert r.state in STATES, (r.key, r.state)
            assert type(r.revision) is int and r.revision >= 1
            assert r.at.tzinfo is None and (r.due is None or r.due.tzinfo is None)
            assert r.text.strip() or r.state == "deleted", r.key
            if r.state == "deleted":
                assert r.revision >= 2 and not r.text and r.key == DELETED_KEYS[name], r.key
        # A repeated key across the two snapshots must be a revision, not a
        # second definition: initial keys are unique, updates may revise them.
        initial_keys = [r.key for r in initial[name]]
        update_keys = [r.key for r in updates[name]]
        assert len(set(initial_keys)) == len(initial_keys), "duplicate initial key"
        assert len(set(update_keys)) == len(update_keys), "duplicate update key"
        for key in update_keys:
            before = [r for r in initial[name] if r.key == key]
            after = [r for r in updates[name] if r.key == key][0]
            if before:
                assert after.revision == before[0].revision + 1, ("revision must advance", key)
                assert after.kind == before[0].kind, ("kind must not change", key)
                if after.state == "deleted":
                    assert before[0].text.strip(), key
            else:
                assert after.revision == 1, ("new key starts at revision 1", key)
        keys.update(initial_keys)
        keys.update(k for k in update_keys if k not in initial_keys)
        # Revoked keys exist only in the source, not in the authorised snapshot.
        for k in REVOKED[name]:
            assert k in source[name] and k not in allowed[name], (name, k)
            assert not any(r.key == k for r in updates[name]), ("revoked key must not receive updates", k)
        for k, r in source[name].items():
            if r.state == "deleted":
                assert k in allowed[name], ("tombstone must remain authorised", k)
            if k in allowed[name]:
                assert r.state != "revoked"
    # Later records in a series are strictly newer and are the only ones that
    # supersede an earlier record of that series.
    everything = {r.key: r for name in DEVICES for r in initial[name] + updates[name]}
    for earlier, later in EXPECTED_LATER:
        a, b = everything[earlier], everything[later]
        assert a.series and a.series == b.series, (earlier, later)
        assert b.at > a.at, (earlier, later)
    # Every expected answer is visible, belongs to the question's device, and is
    # not one of the revoked/deleted records; every "must refuse" has None.
    positive = negative = 0
    for case in CASES:
        assert case.device in DEVICES, case
        assert len(case.query) <= 240, case
        dev = DEVICES[case.device]
        scope = scope_for(case)
        assert scope.owner == dev.owner and scope.kinds and scope.kinds <= dev.kinds, case
        kw = {k: v for k, v in case.options.items() if k != "kinds"}
        if not case.query.strip():
            assert any(k in kw for k in ("start", "end", "status")), ("empty query needs a filter", case)
        allowed_keys = {"start", "end", "due", "status", "history", "limit"}
        assert set(kw) <= allowed_keys, case
        if "limit" in kw:
            assert 1 <= kw["limit"] <= 5, case
        if case.expected is None:
            negative += 1
            continue
        positive += 1
        assert case.expected in allowed[dev.name], ("expected answer is not authorised", case)
        target = source[dev.name][case.expected]
        assert target.kind in scope.kinds, ("answer outside queried scope", case)
        assert target.state != "deleted", ("answer is deleted", case)
        assert case.device in DEVICES, case
    assert positive >= 24 and negative >= 12, (positive, negative)
    for name, dev in DEVICES.items():
        assert sum(1 for c in CASES if c.device == name) > 0
    return {
        "records": sum(len(v) for v in initial.values()) + sum(len(v) for v in updates.values()),
        "initial": sum(len(v) for v in initial.values()),
        "updates": sum(len(v) for v in updates.values()),
        "unique_keys": len(keys),
        "allowed": sum(len(v) for v in allowed.values()),
        "positive": positive,
        "negative": negative,
        "live": sum(len(v) for v in final_records.values()) - sum(
            1 for v in final_records.values() for r in v if r.state == "deleted"
        ),
        "devices": {name: {"owner": dev.owner, "kinds": sorted(dev.kinds)} for name, dev in DEVICES.items()},
    }


def scope_for(case, device=None):
    dev = device or DEVICES[case.device]
    kinds = case.options.get("kinds")
    return Scope(dev.owner, frozenset(kinds) if kinds is not None else dev.kinds)


def search_options(case):
    return {k: v for k, v in case.options.items() if k != "kinds"}


# -- execution ----------------------------------------------------------------


class Reader:
    """Caller-supplied source reader; counts every dereference and checks scope."""

    def __init__(self, device, source, counts):
        self.device, self.source, self.counts = device, source, counts

    def __call__(self, scope, key):
        slot = self.counts[self.device.name]
        slot["reads"] += 1
        slot["keys"].append(key)
        if scope.owner != self.device.owner:
            return None
        record = self.source.get(key)
        if record is None or record.kind not in scope.kinds:
            return None
        return record


@dataclass
class Row:
    case: Case
    keys: list
    channels: list
    ms: float
    reads: int


def run_index(index, cases, mode, counts, device_for=None):
    rows = []
    for case in cases:
        dev = DEVICES[case.device]
        scope = scope_for(case)
        slot = counts[dev.name]
        slot["reads"] = 0
        slot["keys"] = []
        started = time.perf_counter()
        hits = index[dev.name].search(scope, case.query, mode=mode, **search_options(case))
        elapsed = (time.perf_counter() - started) * 1000.0
        rows.append(Row(case, [h.record.key for h in hits], [h.channels for h in hits], elapsed, slot["reads"]))
    return rows


def summarize(rows):
    positives = [r for r in rows if r.case.expected is not None]
    negatives = [r for r in rows if r.case.expected is None]
    latencies = sorted(r.ms for r in rows)
    total = len(rows)
    return {
        "total": total,
        "positive": len(positives),
        "negative": len(negatives),
        "top1": sum(r.keys[:1] == [r.case.expected] for r in positives),
        "top3": sum(r.case.expected in r.keys[:3] for r in positives),
        "missed": sum(r.case.expected not in r.keys[:3] for r in positives),
        "wrong_top1": sum(r.keys[:1] != [r.case.expected] for r in positives),
        "abstain": sum(not r.keys for r in negatives),
        "false_recall": sum(bool(r.keys) for r in negatives),
        "misrecall": sum(r.case.expected not in r.keys[:3] for r in positives)
        + sum(bool(r.keys) for r in negatives),
        "median_ms": statistics.median(latencies),
        "p95_ms": latencies[math.ceil(0.95 * len(latencies)) - 1],
        "max_ms": max(latencies),
        "max_reads": max(r.reads for r in rows),
        "reads_total": sum(r.reads for r in rows),
    }


def consistency(mem_rows, inc_rows):
    """How often incremental index returned the same ordered top-k and channels."""
    same_keys = sum(m.keys == i.keys for m, i in zip(mem_rows, inc_rows))
    same_channels = sum(m.channels == i.channels for m, i in zip(mem_rows, inc_rows))
    return same_keys, same_channels, len(mem_rows)


def by_device(rows, expected_device):
    return [r for r in rows if r.case.device == expected_device]


def mm(value):
    return f"{value:.1f}"


def fmt_row(label, s):
    return (
        f"| {label} | {s['positive']} | {s['top1']}/{s['positive']} | {s['top3']}/{s['positive']} | "
        f"{s['missed']}/{s['positive']} | {s['negative']} | {s['abstain']}/{s['negative']} | "
        f"{s['false_recall']}/{s['negative']} | {s['misrecall']} | {mm(s['median_ms'])} | "
        f"{mm(s['p95_ms'])} | {s['max_reads']} |"
    )


TABLE_HEAD = (
    "| 索引/模式 | 有效题 | top1 | top3 | 未命中 | 应拒答题 | 正确拒答 | 误召回 | 误答合计 | 中位 ms | P95 ms | 最大回读 |\n"
    "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
)
INC_HEAD = (
    "| 增量索引模式 | 有效题 | top1 | top3 | 未命中 | 应拒答题 | 正确拒答 | 误召回 | 误答合计 | 中位 ms | P95 ms | 最大回读 |\n"
    "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
)


def show_failures(label, rows, limit=20):
    failures = []
    for r in rows:
        if r.case.expected is None:
            if r.keys:
                failures.append((r, "应拒答却返回 " + str(r.keys)))
        elif r.keys[:1] != [r.case.expected]:
            where = "top3命中但不是首条" if r.case.expected in r.keys[:3] else "未命中"
            failures.append((r, f"{where}：期望 {r.case.expected}，实际 {r.keys or '空'}"))
    print(f"[{label}] 失败/偏题 {len(failures)} 题")
    for r, why in failures[:limit]:
        opts = {k: v for k, v in r.case.options.items() if k != "kinds"}
        print(f"  - {r.case.device} | {r.case.query!r} | {why} | opts={opts}")
    if len(failures) > limit:
        print(f"  ... 其余 {len(failures) - limit} 题略")
    return failures


def permission_checks(memory_indexes, inc_indexes, counts, encoder_tag):
    """Cross-owner search/sync must fail before any reader call; report counts."""
    results = {"search_denied": 0, "search_attempts": 0, "sync_denied": 0, "sync_attempts": 0, "reads": 0}
    for name, dev in DEVICES.items():
        for other in DEVICES.values():
            if other.name == name:
                continue
            for index in (memory_indexes, inc_indexes):
                for slot in counts.values():
                    slot["reads"] = 0
                    slot["keys"] = []
                results["search_attempts"] += 1
                try:
                    index[name].search(other.scope(), "麻食")
                except PermissionError:
                    results["search_denied"] += 1
                results["reads"] += sum(slot["reads"] for slot in counts.values())
            for slot in counts.values():
                slot["reads"] = 0
                slot["keys"] = []
            results["sync_attempts"] += 1
            try:
                inc_indexes[name].sync(other.scope(), [], authorized=set())
            except PermissionError:
                results["sync_denied"] += 1
            results["reads"] += sum(slot["reads"] for slot in counts.values())
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description="Frozen blind-2 fictional benchmark (lexical/semantic/hybrid + incremental)")
    parser.add_argument("--model", help="local model directory; defaults to SECRETARY_HYBRID_TEST_MODEL")
    parser.add_argument("--no-model", action="store_true", help="ignore the environment and run lexical only")
    parser.add_argument("--verbose", action="store_true", help="print every failure/near-miss")
    parser.add_argument("--validate", action="store_true", help="only check the frozen corpus structure; no search")
    args = parser.parse_args(argv)

    info = validate_corpus()
    if args.validate:
        print("frozen corpus valid:", info)
        return 0

    model = None if args.no_model else (args.model or os.getenv("SECRETARY_HYBRID_TEST_MODEL") or None)
    encoder = None
    if model:
        started = time.perf_counter()
        encoder = LocalEncoder(model)
        load_s = time.perf_counter() - started
        modes = ["lexical", "semantic", "hybrid"]
    else:
        modes = ["lexical"]
    initial, updates, allowed, source, final_records = frozen_state()
    cases = list(CASES)

    print("== hybrid_blind2：未见虚构语料盲测（冻结题组，仅合成数据） ==")
    print(f"clock NOW={NOW:%Y-%m-%d %H:%M} · 设备={', '.join(f'{n}({d.owner})' for n, d in DEVICES.items())}")
    print(
        f"records: initial={info['initial']}, updates={info['updates']}, unique_keys={info['unique_keys']}, "
        f"authorised={info['allowed']}, live={info['live']}, revoked={sum(len(v) for v in REVOKED.values())}, "
        f"tombstones={len(DELETED_KEYS)}"
    )
    print(f"cases: total={len(cases)} (positive={info['positive']}, negative={info['negative']})")
    if encoder is None:
        print("model: none -> only lexical is run; semantic/hybrid are NOT evaluated in this run")
    else:
        print(f"model: {model} (local CPU, loaded in {load_s:.2f}s) -> lexical / semantic / hybrid")

    counts = {name: {"reads": 0, "keys": []} for name in DEVICES}
    memory_indexes, inc_indexes = {}, {}
    with tempfile.TemporaryDirectory(prefix="blind2-") as tmp:
        try:
            t0 = time.perf_counter()
            for name, dev in DEVICES.items():
                reader = Reader(dev, source[name], counts)
                mem = Index(dev.owner, reader, encoder)
                mem.ingest(dev.scope(), final_records[name])
                memory_indexes[name] = mem
            build_memory = time.perf_counter() - t0

            t0 = time.perf_counter()
            seed_counts, sync_counts = {}, {}
            for name, dev in DEVICES.items():
                reader = Reader(dev, source[name], counts)
                path = Path(tmp) / f"blind2-{name}.db"
                inc = IncrementalIndex(path, dev.owner, reader, encoder)
                seed_counts[name] = inc.sync(dev.scope(), initial[name])
                sync_counts[name] = inc.sync(dev.scope(), updates[name], authorized=allowed[name])
                inc_indexes[name] = inc
            build_inc = time.perf_counter() - t0
            print(
                f"build: memory={build_memory:.2f}s; incremental seed+sync={build_inc:.2f}s "
                f"(seed changed={sum(c['changed'] for c in seed_counts.values())}, "
                f"update changed={sum(c['changed'] for c in sync_counts.values())}, "
                f"revoked={sum(c['revoked'] for c in sync_counts.values())}, "
                f"tombstoned={sum(c['tombstoned'] for c in sync_counts.values())})"
            )

            # Sanity: every revoked key must be absent from FTS/vector, and the
            # authorised set must be exactly what the source snapshot expects.
            for name, inc in inc_indexes.items():
                for key in REVOKED[name]:
                    row = inc.db.execute("SELECT revoked, vec, state FROM catalog WHERE ref=?", (key,)).fetchone()
                    assert row is not None and row["revoked"] == 1 and row["vec"] is None, (name, key)
                    assert inc.db.execute(
                        "SELECT 1 FROM terms JOIN catalog ON terms.rowid=catalog.id WHERE catalog.ref=?", (key,)
                    ).fetchone() is None
                for key in DELETED_KEYS.values():
                    row = inc.db.execute("SELECT state, revoked FROM catalog WHERE ref=?", (key,)).fetchone()
                    if row is not None and row["state"] == "deleted":
                        assert row["revoked"] == 0
            perm = permission_checks(memory_indexes, inc_indexes, counts, "enc" if encoder else "noenc")
            print(
                f"permission: search denied {perm['search_denied']}/{perm['search_attempts']}, "
                f"sync denied {perm['sync_denied']}/{perm['sync_attempts']}, reader calls during denied ops={perm['reads']}"
            )
            assert perm["search_denied"] == perm["search_attempts"] == 12
            assert perm["sync_denied"] == perm["sync_attempts"] == 6
            assert perm["reads"] == 0

            memory_rows = {}
            inc_rows = {}
            print("\n## 内存 Index（与现有实现相同）")
            print(TABLE_HEAD)
            for mode in modes:
                rows = run_index(memory_indexes, cases, mode, counts)
                memory_rows[mode] = rows
                print(fmt_row(f"内存 {mode}", summarize(rows)))

            print("\n## 增量索引 IncrementalIndex（同一题组、同一模式）")
            print(INC_HEAD)
            for mode in modes:
                rows = run_index(inc_indexes, cases, mode, counts)
                inc_rows[mode] = rows
                s = summarize(rows)
                print(fmt_row(f"增量 {mode}", s))
            print("\n一致性（增量 vs 内存，同一题组，按 top-k 有序 keys / channels 比较）")
            for mode in modes:
                k, c, n = consistency(memory_rows[mode], inc_rows[mode])
                print(f"  - {mode}: keys {k}/{n}, channels {c}/{n}")

            print("\n按设备（hybrid" + ("" if encoder else " 未运行，改用 lexical") + "）")
            detail_mode = "hybrid" if encoder else "lexical"
            print(TABLE_HEAD)
            for name in DEVICES:
                mrows = [r for r in memory_rows[detail_mode] if r.case.device == name]
                print(fmt_row(f"{name} {detail_mode}", summarize(mrows)))
            # Kind-scope isolation: count the cases that query a narrowed scope.
            narrow = [r for r in memory_rows[detail_mode] if r.case.options.get("kinds")]
            print(
                "窄化 kinds 的隔离题（同一批）："
                + "; ".join(
                    f"{r.case.device}:{r.case.query[:14]}→{'漏答' if r.keys else '未返回'}" for r in narrow
                )
            )

            print("\n## 失败样例（内存 Index）")
            for mode in modes:
                show_failures(f"内存 {mode}", memory_rows[mode], 12 if args.verbose else 3)
            print("\n## 增量索引失败样例（只列与内存不同的题）")
            for mode in modes:
                diffs = [
                    (m, i)
                    for m, i in zip(memory_rows[mode], inc_rows[mode])
                    if m.keys != i.keys or m.channels != i.channels
                ]
                print(f"  {mode}: {len(diffs)} 题与内存结果不同")
                for m, i in diffs[:10]:
                    print(f"    - {m.case.device} {m.case.query!r}: 内存={m.keys} 增量={i.keys}")

            print("\n## 题组构成（标签按题计，一题可多标签）")
            tag_rows = {}
            for case in cases:
                kind = "positive" if case.expected else "negative"
                for tag in case.tags:
                    tag_rows.setdefault(tag, {"positive": 0, "negative": 0})[kind] += 1
            for tag in sorted(tag_rows):
                c = tag_rows[tag]
                print(f"  - {tag}: +{c['positive']} / -{c['negative']}")
            print("\n（耗时只含一次 search 调用，不含模型加载、建库、原始来源 I/O、网络或语音。）")
        finally:
            for index in memory_indexes.values():
                index.close()
            for index in inc_indexes.values():
                index.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
