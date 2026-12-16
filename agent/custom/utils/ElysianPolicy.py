"""乐土决策使用同一份本局记录；纯函数可离线回放。"""
import re
from dataclasses import dataclass, field, asdict
from .CharacterProfiles import CHARACTER_PROFILES

GATE_NAMES = {1: "鏖灭", 2: "真我", 3: "空梦", 10: "商店", 11: "戒律", 12: "螺旋", 13: "商店", 14: "天慧", 15: "繁星", 17: "无限", 18: "刹那", 19: "黄金", 20: "救世", 21: "旭光", 22: "浮生", 23: "首领"}
DISABLABLE_FAMILIES = {"鏖灭"}
# 暂停菜单“增益列表”里会出现的英桀名；角色专属与核心由 characters 目录汇总。
FAMILY_MARKERS = ("空梦", "繁星", "戒律", "天慧", "浮生", "无限", "旭光", "刹那", "救世")
# 商店与混合奖励没有体系标题，按刻印名称和核心效果识别鏖灭。
# 普通名称不含“鏖灭”，不能只过滤这两个字。
AOMIE_MARKERS = ("鏖", "赤骨", "剑锋·剑冢", "无妄·无心", "唯神·唯我",
                 "狂信·狂人", "命路·命舛", "无死·无生", "千钧·千转",
                 "非人·非鬼", "一人·一面", "焚身·焚骨", "故土·故国",
                 "燃血解放", "燃血狱衣")


def known_signets():
    """全部角色档案里出现过的刻印名，用于判断第一层是否已经弹出初始专属。"""
    names = set(FAMILY_MARKERS)
    for variants in CHARACTER_PROFILES.values():
        for profile in variants.get("variants", {}).values():
            plan = profile.get("signet_plan", {})
            names.add(profile.get("requires_signet", ""))
            names.update(plan.get("exclusive", []))
            names.update(plan.get("cores", []))
    names.discard("")
    return tuple(sorted(names))


KNOWN_SIGNETS = known_signets()


def key_exclusives(profile):
    """关键专属：必需刻印加方案里的下一个；方案抄写有误时也不会漏掉必需项。"""
    required = profile.get("requires_signet", "")
    others = [name for name in profile.get("signet_plan", {}).get("exclusive", []) if name != required]
    return ([required] if required else []) + others[:1]


@dataclass
class RunState:
    role: str = "窈窕谍影"
    variant: str = "elysian_huashang"
    floor: int = 0
    total: int = 17
    role_verified: bool = False
    build_verified: bool = False
    acquired: list = field(default_factory=list)
    families: dict = field(default_factory=dict)
    phase: str = "准备"
    target: str = ""
    result: str = "运行中"
    reason: str = ""
    # 默认为原实测策略。小助手仅传入当前任务中明确启用的自定义项。
    exclusive_priority: list = field(default_factory=list)
    buff_priority: list = field(default_factory=list)
    gate_priority: list = field(default_factory=list)
    disabled_families: list = field(default_factory=list)
    shop_enabled: bool = True
    trial: bool = False
    shop_after: list[int] = field(default_factory=list)
    shop_visits: list[int] = field(default_factory=list)
    signet_priority: list = field(default_factory=list)
    signet_families: dict[str, str] = field(default_factory=dict)
    keyboard_ultimate: bool = False

    def __post_init__(self):
        self.signet_priority = normalize_signet_priority(self.signet_priority)

    def has(self, name):
        key = compare_key(name)
        return bool(key) and any(key in compare_key(s) for s in self.acquired)
    def record(self, text, family=""):
        # 暂停页可能同时出现「猫眼」的祝福+和简称“猫眼”，按选卡用的标题去重。
        key = signet_key(text)
        if key and not any(key == signet_key(s) for s in self.acquired):
            self.acquired.append(text)
            if family: self.families[family] = self.families.get(family, 0) + 1
    def to_dict(self): return asdict(self)


def normalize(text):
    text = text.replace("＋", "+").replace("／", "/")
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[麈塵麋]灭|鏖天", "鏖灭", text).replace("黃金", "黄金").replace("煥世", "焕世")
    # 「唯神·唯我·唯一」末尾的一常被识别为破折号，不能直接丢掉。
    return re.sub(r"唯—(?=\+\d|$)", "唯一", text)


def compare_key(text):
    """比较用的归一化：OCR 会把逗号/间隔号/空格读成不同形状，比对时不依赖这些符号。"""
    # 同一件「毁谤硫磺之息」在多帧中可能交替读作「毀」和「毁」。
    text = text.replace("毀", "毁")
    return re.sub(r"[\s,，、·•・.。:：;；!！?？\-—_/／|｜()（）\[\]【】「」『』“”\"'‘’♪♫♥♡★☆×]", "",
                  normalize(text)).lower()


def signet_key(title):
    """商店、选卡与配置共用名称。等级和「的祝福」外包装不参与排序。"""
    key = compare_key(title)
    key = re.sub(r"(?:专属|普通|增幅|核心)$", "", key)
    key = re.sub(r"\+\d*$", "", key)
    return re.sub(r"(?:的祝福|的刻印)$", "", key)


def normalize_signet_priority(names):
    """只接收有顺序的名称列表。保留首个写法，不把单字和标点当成匹配规则。"""
    if not isinstance(names, (list, tuple)):
        return []
    unique = {}
    for name in names:
        if isinstance(name, str):
            key = signet_key(name)
            if sum(c.isalpha() for c in key) >= 2:
                unique.setdefault(key, name.strip())
    return list(unique.values())


# 缩写只在已知核心的完整标题上匹配，避免把普通刻印中相同的两个字误当成核心。
CORE_KEYS = {signet_key(core) for character in CHARACTER_PROFILES.values()
             for profile in character["variants"].values()
             for core in profile.get("signet_plan", {}).get("cores", [])}
SIGNET_FAMILIES = set(GATE_NAMES.values()) - {"商店", "首领"}


def signet_family(title, state):
    """以实测对应表、当前角色专属、已知核心标题为依据。商店本身不是刻印体系。"""
    key = signet_key(title)
    learned = state.signet_families.get(key)
    if learned in SIGNET_FAMILIES:
        return learned
    profile = CHARACTER_PROFILES[state.role]["variants"][state.variant]
    exclusives = [profile["requires_signet"], *profile.get("signet_plan", {}).get("exclusive", [])]
    if key and any(signet_key(name) == key for name in exclusives):
        return "真我"
    if key in CORE_KEYS:
        families = {name for name in SIGNET_FAMILIES if name in key}
        if len(families) == 1:
            return families.pop()
    return ""


def signet_disabled(text, state, family=""):
    if family and family in state.disabled_families:
        return True
    # OCR 可能将间隔号读成其他符号或省略，名称比对不依赖间隔号。
    text = compare_key(text)
    return "鏖灭" in state.disabled_families and any(
        compare_key(marker) in text for marker in AOMIE_MARKERS
    )


def score_signet(text, state, detail="", family=""):
    return _evaluate_signet(text, state, detail, family)[0]


def signet_reason(title, state, detail="", family=""):
    return _evaluate_signet(title, state, detail, family)[1]


def _evaluate_signet(text, state, detail, family):
    """说明可用于禁用过滤、普通增益评分，但不能用来认定专属或核心。"""
    if family not in SIGNET_FAMILIES:
        family = signet_family(text, state)
    if signet_disabled(text, state, family) or (detail and signet_disabled(detail, state)):
        return -10000, "命中禁用刻印"
    text = normalize(text)
    title = signet_key(text)
    if not title:
        return -1000, "无法确认刻印名称"
    if any(signet_key(item) == title for item in state.acquired):
        return -1000, "本局已获得同名刻印"
    profile = CHARACTER_PROFILES[state.role]["variants"][state.variant]
    required = profile["requires_signet"]
    # 名单再长，末项的 2100 分也高于旧版自选专属的 2050 分。
    priority = normalize_signet_priority(state.signet_priority)
    first = 2100 + len(priority)
    if required and compare_key(required) in title:
        if state.has(required):
            return -1000, f"本局已获得必需专属「{required}」"
        return first, f"流派必需专属「{required}」"
    plan = profile.get("signet_plan", {})
    exclusive = next(((i, name) for i, name in enumerate(plan.get("exclusive", []))
                      if name and compare_key(name) in title), None)
    if exclusive and state.has(exclusive[1]):
        return -1000, f"本局已获得专属「{exclusive[1]}」"
    core = next((name for name in plan.get("cores", []) if name and compare_key(name) in title), None)
    if core and state.has(core):
        return -1000, f"本局已获得核心「{core}」"
    for rank, name in enumerate(priority, 1):
        key = signet_key(name)
        if key in SIGNET_FAMILIES:
            if key == family:
                return first - rank, f"自定义体系优先级第 {rank} 名「{family}」"
        elif key == title or (title in CORE_KEYS and key in title):
            return first - rank, f"自定义刻印优先级第 {rank} 名「{name}」"
    for i, pattern in enumerate(state.exclusive_priority):
        if re.search(pattern, text):
            if state.has(text):
                return -1000, "本局已获得该自选专属"
            return 2050-i*10, f"自选专属第 {i+1} 名"
    if exclusive:
        return 2000 - exclusive[0]*100, f"流派推荐专属「{exclusive[1]}」"
    if core:
        return 1500, f"流派推荐核心「{core}」"
    if any(n in text for n in ("风致", "霆袭")):
        return -100, "低优先级专属"
    # 选卡和商店的说明常带标题，离线归档中的标题还可能已去掉等级。
    text = re.sub(r"^\+\d*", "", normalize(detail).removeprefix(text)) or text
    # 原来的雷伤过滤只适用于华裳。没有声明伤害类型的流派不武断地排除冰、火、物理。
    damage = profile.get("damage_type", "雷电" if state.variant == "elysian_huashang" else "")
    types = {name for name in ("物理", "元素", "雷电", "冰冻", "火焰") if name in text}
    if damage and types and damage not in types and not (damage != "物理" and "元素" in types):
        return -200, f"不适配当前流派的{damage}伤害"
    if re.search("受到的.*伤害.*(低|降低|减少)", text) and "敌人" not in text and "造成" not in text:
        return 20, "降低自身受到的伤害"
    if re.search("敌人.*(攻击|造成的).*伤害.*(降低|减少)", text) and "提高" not in text:
        return 20, "降低敌人造成的伤害"
    actions = set(profile.get("opening", [])) | set(profile.get("cycle", [])) | set(profile.get("entry", []))
    for name, cycle in profile.get("cycle_by_signet", {}).items():
        if state.has(name):
            actions.update(cycle)
    actions.update(action[5:] for action in tuple(actions) if action.startswith("hold_"))
    if profile.get("hold_attack"):
        actions.add("attack")
    if state.keyboard_ultimate and profile.get("desktop_ultimate"):
        actions.add("ultimate")
    # 只认开头明确要求主动施放的条件。减少必杀技冷却、普攻或武器技均可触发等另算。
    trigger = re.match(r"(?:角色|女武神|自身)?(?:使用|释放|开启|发动)"
                       r"(武器(?:主动)?技(?:能)?|必杀技)(?:之后|后|时)(?!或)", text)
    if trigger:
        skill = trigger[1]
        action = "ultimate" if skill == "必杀技" else "weapon"
        if not (profile.get(action) or action in actions):
            return -100, f"当前出招表未使用{skill}，无法主动触发"
    # 减免本身不算全伤增益。若同一张卡还提供输出效果，继续评估该效果。
    mitigation = "全伤害减免" in text and "敌人" not in text
    text = text.replace("全伤害减免", "减免")
    patterns = {
        "全伤": r"全伤害", "双伤": r"物理.*元素|元素.*物理",
        "易伤": r"敌人受到的.*伤害", "元素": r"(元素|雷电|冰冻|火焰)伤害",
        "物理": r"物理伤害", "生命上限": r"生命.*上限",
        "能量上限": r"能量.*上限", "双限提升": r"生命.*能量|能量.*生命",
        "回复能量": r"回复.*能量|恢复.*能量",
    }
    for i, category in enumerate(state.buff_priority):
        if category in patterns and re.search(patterns[category], text):
            return 1000-i*20, f"自定义增益第 {i+1} 名「{category}」"
    penalties = 0
    for skill, action in (("必杀技", "ultimate"), ("极限闪避", "dodge"),
                          ("星之?环爆发", "star_ring"), ("武器(主动|技)", "weapon"),
                          ("普通攻击|普攻", "attack")):
        if re.search(skill, text) and not (profile.get(action) or action in actions):
            penalties = 150
            break
    values = [("穿透", 450, "穿透"), ("敌人受到的.*(全|元素|雷电|冰冻|火焰|物理).*伤害", 400, "易伤"),
              ("(武器|普通攻击|普攻|必杀技).*(伤害|冷却)", 350, "招式伤害或冷却"),
              ("全伤害", 300, "全伤害"), ("(物理|元素|雷电|冰冻|火焰)伤害", 290, "属性伤害"),
              ("能量上限", 240, "能量上限"), ("生命.*上限", 230, "生命上限"),
              ("回复.*生命", 180, "回复生命"), ("回复.*能量", 150, "回复能量")]
    fallback = (20, "降低自身受到的伤害") if mitigation else (50, "未匹配推荐增益")
    value, reason = max(((v, label) for pattern, v, label in values if re.search(pattern, text)),
                        default=fallback)
    if penalties:
        reason += "，当前出招表未使用对应招式"
    return value - penalties, reason


def _priority_gates(state):
    """体系项长期生效；按名称追寻的刻印拿到后，恢复该门原有的排序。"""
    acquired = {signet_key(title) for title in state.acquired}
    for name in normalize_signet_priority(state.signet_priority):
        key = signet_key(name)
        if key in SIGNET_FAMILIES or key == "商店":
            yield key
            continue
        if key in acquired:
            continue
        family = signet_family(name, state)
        if family:
            yield family
            continue
        # 简称可能对应多个核心。仅在能确定唯一体系时用于选门。
        matches = {core for core in CORE_KEYS if key in core}
        if not matches or matches & acquired:
            continue
        families = {signet_family(core, state) for core in matches}
        if len(families) == 1 and "" not in families:
            yield families.pop()


TRIAL_LAST_FLOOR = 9


def shop_due(state):
    """普通流程只在指定战后安排商店。七层只有首领门时，在八层后补一次。"""
    if state.trial or not state.shop_enabled:
        return False
    if not state.shop_after:
        return True
    for target in state.shop_after:
        if state.floor == target or (target == 7 and state.floor == 8):
            return not any(target <= seen <= state.floor for seen in state.shop_visits)
    return False


def visit_stall(state):
    """进门后 HUD 会加一层。只在本次计划对应的房间打开摊位。"""
    if state.trial or not state.shop_enabled:
        return False
    if not state.shop_after:
        return True
    return any((state.floor == f + 1 or (f == 7 and state.floor == 9))
               and not any(f <= seen <= state.floor for seen in state.shop_visits)
               for f in state.shop_after)


def gate_order(state):
    if state.trial and not 1 <= state.floor < TRIAL_LAST_FLOOR:
        return []
    profile = CHARACTER_PROFILES[state.role]["variants"][state.variant]
    plan = profile.get("signet_plan", {})
    order = list(plan.get("gates", []))
    if not order:
        order = ["真我"] + [name for name in GATE_NAMES.values() if name not in ("真我", "商店", "首领")]
    if "真我" in order and all(state.has(s) for s in key_exclusives(profile)):
        order.remove("真我"); order.append("真我")
    # 拿到某体系的核心后把该体系降位：体系与核心名都从当前角色档案推导，
    # 不再写死某一角色的核心名。真我由上面的专属规则单独处理。
    completed = [family for family in order[:6] if family != "真我"
                 and any(family in core and state.has(core) for core in plan.get("cores", []))]
    # 保留多个已完成体系之间的原顺序，也不把本来靠后的门提前。
    order = [family for family in order if family not in completed]
    order[6:6] = completed
    if state.gate_priority:
        order = list(dict.fromkeys(state.gate_priority + order))
    order = [*_priority_gates(state), *order]
    if not state.trial and state.shop_after:
        order = [name for name in order if name != "商店"]
        if shop_due(state):
            order.insert(0, "商店")
    if state.trial and state.floor >= 3:
        order.insert(0, "商店")
    if state.floor == 16:
        order.insert(0, "首领")
    return [name for name in dict.fromkeys(order + ["商店", "首领"])
            if name not in state.disabled_families
            and not (state.trial and (name == "首领" or (name == "商店" and state.floor < 3)))]


def choose_gate(detections, state):
    order = gate_order(state)
    candidates = [r for r in detections if GATE_NAMES.get(r.get("cls_index")) in order and r.get("score", 0) >= .55]
    if not candidates: return None
    return min(candidates, key=lambda r: (order.index(GATE_NAMES[r["cls_index"]]), -r["score"]))


# 卡片标题：真我/专属写作「XX」的祝福+，普通/增幅带 +等级；核心名可能是独立一行。
TITLE_END = re.compile(r"(?:的祝福\+?|的刻印|\+\d+)(?:专属|普通|增幅|核心)?$")
TITLE_LABELS = ("普通", "增幅", "核心", "专属")
# 桌面端卡片左上角的「LShift +1」有时拆成两段，不能将它读成带等级的标题。
KEY_HINT = re.compile(r"(?i)^(?:lshift|rshift|shift|ctrl|alt|tab|space|enter|esc|[a-z]{1,3})?(?:\+\d+)?$")


def choice_rows(items):
    """按标题而非固定三等分划分卡片。桌面端第三个标题有时在 y=626。"""
    lines = sorted(
        (i for i in items if i["box"][0] >= 510 and 170 <= i["box"][1] < 650
         and not KEY_HINT.fullmatch(normalize(i["text"]))),
        key=lambda i: (i["box"][1], i["box"][0]),
    )
    labels = [i for i in lines if normalize(i["text"]) in TITLE_LABELS]
    candidates = [i for i in lines if normalize(i["text"]) not in TITLE_LABELS]
    titles = []
    for line in candidates:
        text = normalize(line["text"])
        if len(text) <= 24 and (TITLE_END.search(text) or text.count("·") >= 3):
            titles.append(line)
    # 黄金的咏叹、无限的「M」等没有固定后缀。只认与类型标签同行的字，
    # 不用远处的描述补齐 OCR 漏掉的标题。
    for label in labels:
        anchor = label["box"][1]
        # 右侧推荐图标偶尔被读成单字，纵向比标题更靠近类型标签。
        nearby = [i for i in candidates if i["box"][0] < 1000 and abs(i["box"][1] - anchor) <= 20
                  and len(normalize(i["text"])) <= 20]
        if nearby and not any(abs(i["box"][1] - anchor) <= 20 for i in titles):
            titles.append(min(nearby, key=lambda i: abs(i["box"][1] - anchor)))

    rows = []
    for title in sorted(titles, key=lambda i: i["box"][1]):
        _, top, _, height = title["box"]
        center = top + height // 2
        if rows and center - rows[-1]["point"][1] <= 40:
            continue
        # 不跨下一张卡的标题/标签。限制最大跨度，以免中间卡片漏识别时读取它的说明。
        bottom = min([top + 145] + [i["box"][1] - 8 for i in titles + labels
                                    if i["box"][1] > top + 40])
        description = [i["text"] for i in candidates if center <= i["box"][1] < bottom
                       and i is not title]
        rows.append({
            "text": normalize(title["text"]),
            "detail": " ".join([title["text"], *description]),
            "point": (580, center),
        })
    return rows


def signet_detail_open(items):
    """术语弹层的关闭 X 与左侧说明文本共同确认，底层刻印正文也可能被 OCR 读出。"""
    if read_floor(items) or any("战况报告" in r["text"] or "抵达层数" in r["text"] for r in items):
        return False
    close = any(normalize(i['text']).upper() in ('X', '×') and
                i['box'][0] > 1180 and i['box'][1] < 85 for i in items)
    # 战斗伤害数字也会落在这个区域，应当能读到实际的中文说明。
    body = any(180 <= i['box'][0] < 400 and 270 <= i['box'][1] < 500
               and re.search(r"[\u4e00-\u9fff]{2}", normalize(i["text"])) for i in items)
    return close and body


def read_floor(items):
    # 按位置合并相邻的「1」「7/17」等碎片，避免只取第二个文本框读成 7 层。
    parts = []
    previous = None
    for item in sorted(items, key=lambda i: i["box"][0]):
        x, y, w, h = item["box"]
        if x >= 310 or y >= 75:
            continue
        text = normalize(item["text"])
        if (previous and x <= previous[0] + 20 and abs(y - previous[1]) <= 15
                and not ("/" in parts[-1] and "/" in text)):
            parts[-1] += text
        else:
            parts.append(text)
        previous = x + w, y
    for block in parts:
        for match in re.finditer(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)", block):
            floor, total = map(int, match.groups())
            # 通关后进入额外英桀房间仍显示分母 17。其他超出总层数的读数不可信。
            if 1 <= floor <= total <= 22 or (floor, total) == (18, 17):
                return floor, total
    # 减负模式左上角只有「第N层」（没有 n/17 计数），用它兜底；总层数仍是 17。
    match = re.search(r"第(\d{1,2})层", "".join(parts))
    if match:
        floor = int(match.group(1))
        if 1 <= floor <= 22: return floor, 17
    return None


def read_score(items):
    """读取左上角关卡得分。仅接受同一行紧邻标签的独立数字，不拼接相邻计数。"""
    parts = []
    for item in items:
        x, y, w, h = item["box"]
        if 0 <= x + w/2 <= 250 and 60 <= y + h/2 <= 160:
            parts.append((x, x + w, y + h/2, item["text"].strip()))
    parts.sort()
    scores = set()
    for index, (_, right, cy, text) in enumerate(parts):
        # OCR 可能将“得分”、“：”和数字分成三框。数值自身必须完整落在一个框内。
        if not text.startswith("得"):
            continue
        for x, end, other_y, value in parts[index + 1:]:
            if re.search(r"\d", text) or x - right > 36:
                break
            if abs(other_y - cy) > 10:
                continue
            text += value
            right = end
        match = re.fullmatch(r"得\s*分\s*[:：]?\s*(\d{1,5})", text)
        if match:
            scores.add(int(match.group(1)))
    return scores.pop() if len(scores) == 1 else None


def _coin_amount(text):
    """只接受完整的银币数字，不能把价格、折扣和等级数字拼在一起。"""
    match = re.fullmatch(r"\s*(?:银币\s*[:：]?\s*)?(0|[1-9]\d{0,4}|[1-9]\d?[,，]\d{3})\s*", text)
    return int(re.sub("[,，]", "", match[1])) if match else None


def read_shop_coins(items):
    """读取购买刻印页右上角的余额。0 是有效余额，缺失和冲突返回 None。"""
    amounts = set()
    for item in items:
        x, y, w, h = item["box"]
        if 1120 <= x + w/2 <= 1280 and 0 <= y + h/2 <= 75:
            amount = _coin_amount(item["text"])
            if amount is not None:
                amounts.add(amount)
    return amounts.pop() if len(amounts) == 1 else None


SHOP_UNAVAILABLE = re.compile(
    r"售[罄空完尽出]|已售|已购|已拥有|不可购买|无法购买|银币不足|未解锁|soldout", re.I
)


def shop_page(items):
    """关内商店有左侧标签和右下购买按钮。入口不依赖此前的楼层或移动状态。"""
    tabs = {normalize(i["text"]) for i in items
            if i["box"][0] < 280 and 50 <= i["box"][1] <= 310}
    if not {"购买刻印", "升级刻印"} <= tabs:
        return False
    action = any(normalize(i["text"]) in {"购买刻印", "升级刻印"}
                 and i["box"][0] >= 970 and i["box"][1] >= 605 for i in items)
    return action or (read_shop_coins(items) is not None and bool(shop_rows(items)))


def sold_in_shop(items, title, *, clipped=False):
    """同价商品很多，只有目标标题下方的售罄标记能确认具体买到了哪一件。"""
    positions = [i["box"][1] for i in items if 350 <= i["box"][0] < 1100
                 and 75 <= i["box"][1] < 630 and signet_key(i["text"]) == signet_key(title)]
    if len(positions) != 1:
        return False
    top = positions[0]
    anchors = [i["box"][1] for i in items if 1100 <= i["box"][0] < 1280
               and normalize(i["text"]) in ("普通", "增幅", "核心")]
    bottom = min([630] + [y - 15 for y in anchors if y > top + 15])
    left = [(i["box"][1], normalize(i["text"])) for i in items
            if 350 <= i["box"][0] < 530 and top < i["box"][1] < bottom]
    marks = [y for y, text in left if 35 <= y - top <= 165
             and re.fullmatch(r"已售[罄空完尽出]?|售罄", text)]
    if clipped:
        # 固定底栏切掉末行红字。仅接受末件四行说明下方已核对过字形的残缺标记。
        if marks or bottom != 630 or not 450 <= top <= 470:
            return False
        mark = 615
    elif len(marks) == 1:
        mark = marks[0]
    else:
        return False
    if mark - top <= 120:
        return True
    # 四行说明的「爪」售罄标记距标题 151px。长行必须有同排等级和连续正文，
    # 避免下一件等级漏读时把它的售罄标记算给仍有标价的本件。
    if not any(abs(y - top) <= 15 for y in anchors) or any(
            1100 <= i["box"][0] < 1220 and top < i["box"][1] <= mark
            and _coin_amount(i["text"]) is not None for i in items):
        return False
    lines = sorted(y for y, text in left if top + 20 < y < mark and text)
    if clipped and len(lines) != 4:
        return False
    return (len(lines) >= 3 and 30 <= lines[0] - top <= 48
            and all(18 <= b - a <= 40 for a, b in zip(lines, lines[1:] + [mark])))


def shop_rows(items):
    """根据右侧等级定位滚动中的商品行，只返回标题和标价都能确认的可购刻印。"""
    # 仅取商品区，不含底部购买按钮、左侧操作栏和右上角余额。
    cells = sorted((item["box"][1], item["box"][0], item["text"]) for item in items
                   if 350 <= item["box"][0] < 1280 and 75 <= item["box"][1] < 630)
    anchors = sorted({y for y, x, text in cells
                      if x >= 1100 and 80 < y < 620 and normalize(text) in ("普通", "增幅", "核心")})
    rows = []
    for index, anchor in enumerate(anchors):
        # 标签漏读时也不能把下一行的价格和说明归给本行。
        bottom = min(anchor + 130, anchors[index + 1] - 15 if index + 1 < len(anchors) else 630)
        row = [(y, x, text) for y, x, text in cells if anchor - 15 <= y < bottom]
        if SHOP_UNAVAILABLE.search(normalize("".join(text for _, _, text in row))):
            continue
        lines = [(y, normalize(text)) for y, x, text in row
                 if x < 1100 and not KEY_HINT.fullmatch(normalize(text))]
        titles = [(y, text) for y, text in lines if abs(y - anchor) < 20
                  and len(text) <= 28 and re.search(r"[\u4e00-\u9fff]", text)
                  and not re.search(r"购买刻印|升级刻印|[%％]", text)]
        if len(titles) != 1:
            continue
        title_y, title = titles[0]
        # 右边缘滚动条在 1080p 偶尔被识别成孤立的「5」。真实标价起点在 x≈1150..1190，
        # 数字不会从滚动条区域开始。价格栏内多种读数仍然拒买。
        prices = {_coin_amount(text) for _, x, text in row if 1100 <= x < 1220}
        prices.discard(None)
        if len(prices) != 1 or 0 in prices or title_y + 25 >= bottom:
            continue
        rows.append({"title": title, "text": "".join(text for _, text in lines),
                     "price": prices.pop(), "y": title_y + 25})
    return rows
