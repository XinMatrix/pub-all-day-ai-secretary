"""Read-only filters chosen by the assistant. Never accept an owner, path or tool."""
import datetime as dt
import re


WINDOWS = {"plans", "tasks", "speech", "activity", "diary", "meals", "promises"}
DIRECT = {"memory_tree", "search", "documents", "catalog", "items", "facts", "history", "related",
          "projects","project_links","project_list","active_projects","by_tool","tools","images","folders","direct_messages"}
RULES = """
优先区分查询已有记录、委托做事、普通聊天和引用。普通知识、建议、假设或转述不查档案。
默认已连接本人的档案，包括日程、口述记录、电脑文档。回顾自己、询问已有安排、查阅或列出已存资料时必须用 archive，不要反问存储位置或猜测。只选择检索范围，不生成记录内容。
输出 {"action":"archive","view":"范围","query":"核心检索词"}。query 必填，1到120字，保留必要实体或简短主题。
询问人物身份、称呼、地点、住处、工作地点、职业或偏好用 facts，query 保留所问姓名或称呼，field 只能填所问的属性，区分位置、住处、工作地点和职业。追问中他和她可能是同音转写，按最近唯一明确的人物理解，指代不明先问清楚。同音姓名不要自行合并。不要自行推测亲属关系或现时地点。查其他具体事实用 search；按页查已存文档内容用 documents，提取文档名或内容关键词；只列文档用 catalog；查实体物品位置或用途用 items，提取物品名或标签。电脑中的代码、文件目录和项目资源优先使用下列项目视图。
查电脑项目、官网台账、项目目录、进度、功能或根据描述识别项目用 projects，query 只给项目名、编号、别名或能识别项目的核心内容，去掉提问套话。可用 focus 表示要查的属性。列出电脑项目用 project_list。
项目专门查询优先用以下视图，不带 focus。哪些项目还在进行用 active_projects。按开发工具反查项目用 by_tool，query 仅含工具名。查询某个项目的开发工具、图片路径、源码或文件夹位置，分别用 tools、images、folders，query 仅含项目名或编号。查已导入的个人微信私聊内容用 direct_messages，query 只含联系人名或话题。不允许自动申请导出或访问群聊。
查项目依赖、展示关系或跨项目联系时用 project_links，query 必须只含起点名称，明确第二个项目时用 focus 给出终点名称，不要把两个项目合在 query 里。只查项目卡时不要调用 personal。
明确要跨记忆目录、按主题找散落的经历或查五级目录原文，用 memory_tree，query 只给简短的核心原词或目录名。指定时间或单一资料库不使用此视图。
当用户明确要求汇总同一人或项目的多类资料（包括关联文档、待办、人物记录）时，用 related，query 仅给一个具体人名、已知别名或项目名，保留区分同名的限定词。单独查询一种范围时不能扩大范围。
按时间回顾时，view 选择 plans（日程和待办合看，包括未明确指明来源的个人时间安排）、tasks（仅未完成的待办提醒）、speech（原话）、activity（活动记录）、diary（日记概览）、meals（饮食）、promises（承诺）。
回顾说过、聊过、问过的内容用 speech。只有明确限定话题时另给 focus，填原话中的具体关键词。泛问整个时段时不要加 focus，也不要沿用上一轮的话题。
这些时间范围必须另加 start 和 end 两个本地时间字段，格式 YYYY-MM-DDTHH:MM，含起点不含终点，整天到次日零点，周一为一周开始。未来短时安排从当前时间算起。最多31天。仅 meals 可加 slot 取早餐、午餐、晚餐。
超范围或时间不明确且无法结合上下文确定时先澄清。只有明确指定手机提醒才用 agenda，明确指定手机记忆才用 recall。仅明确查询专门的个人资料库业务才用 personal。
不要使用公开搜索来查个人资料，不得在查询中包含凭据。
"""


def filters(obj):
    view = obj.get("view")
    if not isinstance(view, str) or view not in WINDOWS | DIRECT:
        raise ValueError("Unknown archive view")
    fields = {"action", "query", "view"}
    option = "field" if view == "facts" else "focus" if view in ("plans", "promises","projects","project_links","speech") else None
    if option and option in obj:
        value = obj[option]
        if not isinstance(value, str) or not value.strip() or len(value) > 48:
            raise ValueError("Invalid qualifier")
        fields.add(option)
    if view in WINDOWS:
        fields.update(("start", "end"))
        if view == "meals" and "slot" in obj:
            if obj["slot"] not in ("早餐", "午餐", "晚餐"):
                raise ValueError("Unknown meal")
            fields.add("slot")
    if set(obj) != fields:
        raise ValueError("Invalid archive fields")
    if view in WINDOWS:
        if isinstance(obj["end"], str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T24:00", obj["end"]):
            # Midnight belongs to the next date. Never accept other 24:xx clocks.
            date = dt.date.fromisoformat(obj["end"][:10])
            if date == dt.date.max:
                raise ValueError("Date out of range")
            obj = dict(obj, end=(date + dt.timedelta(days=1)).isoformat() + "T00:00")
        def local(value):
            if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}", value):
                raise ValueError("Bad local time")
            return dt.datetime.fromisoformat(value)
        if not dt.timedelta() < local(obj["end"]) - local(obj["start"]) <= dt.timedelta(days=31):
            raise ValueError("Invalid date range")
    return {key: obj[key] for key in fields - {"action", "query"}}
