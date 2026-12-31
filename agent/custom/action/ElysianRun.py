"""MuMu 深层序列流程。每次只根据当前画面推进一步，出招仍由角色模块负责。"""
import json
import os
import re
import time
import traceback
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from PIL import Image
from maa.custom_action import CustomAction
from .Role.CharacterCombat import CharacterCombat
from .ElysianPanelAction import ElysianPanelAction
from ..utils.ElysianPolicy import (RunState, FAMILY_MARKERS, GATE_NAMES, KNOWN_SIGNETS, TRIAL_LAST_FLOOR,
    normalize, compare_key, signet_key, choose_gate, choice_rows, gate_order,
    read_floor, read_score, read_shop_coins, shop_page, shop_rows, sold_in_shop,
    signet_detail_open, key_exclusives, shop_due, visit_stall)
from ..utils.ElysianContinuity import hud_identity, resume_origin
from ..utils.ElysianDifficulty import DIFFICULTIES
from ..utils.ElysianRecovery import recover_frame
from ..utils.ElysianFocus import guard_stage, guarded_step
from ..utils.ElysianVision import (dormant_anchors, merchant_orb, red_portals, selected_signet,
                                   shop_row_selected, shop_sale_glyphs)
from ..utils.ElysianSignets import load_families, log_candidates, rank_rows, ShopInventory
from ..utils import DesktopInput, MoveInput
from ..utils.CharacterProfiles import CHARACTER_PROFILES


# 进入第一层后游戏还会播放出生动画并生成初始专属刻印，过早打开暂停菜单
# 会把“尚未选择”误判为“没有必需专属”。
INITIAL_SIGNET_GRACE_S = 8
GATE_CLICK_CHECK_S = 3
GATE_LOAD_WAIT_S = 30
# 点击「前往」后若既没切层也没有加载迹象（常见于擦过传送门：OCR 短暂看到「前往」），
# 先反向走一小步 + 转视角，再重新靠近最近的门；重试有上限，用尽后回到原有超时逻辑。
GATE_ENTER_RETRY_S = 5.0
GATE_ENTER_RECOVERIES = 3
GATE_CLICK_OFFSETS = (80, 0, 110)
# 桌面端「前往」长条更窄且更靠右：偏移与兜底点各用一套，避免第三次点击落到框外。
GATE_CLICK_OFFSETS_PC = (40, 0, 70)
GATE_CLICK_MAX_ATTEMPTS = 6
GATE_AFTER_PAUSE_ATTEMPTS = 3
GATE_PAUSE_WAIT_S = 10
# 商店层绕行上限，途中一旦看见门框就停止直走。
SHOP_PASS_STEPS = 8
# 店主对话关闭后会短暂露出旧的「R 商店」提示，等页面切换后再考虑重试。
SHOP_OPEN_WAIT_S = 5
# 传送锚点面板（减负/挑战奖励层）：三张卡位置固定，门名是卡片顶部文字（1280×720 逻辑坐标）
GATE_PANEL_BANDS = ((0, 500), (500, 795), (795, 1280))
GATE_PANEL_POINTS = ((352, 350), (647, 350), (943, 350))
GATE_PANEL_WAIT_S = 1.2
# 不同场景背景下「前往」小卡片的 OCR 可能整体读不到；门名已确认时按门前标准位置补点。
GATE_BLIND_READS = 3
GATE_BLIND_PROMPT = (728, 285)
# 1080p 窗口实测「前往」文字中心（换算到 1280×720）：桌面端比模拟器右移约 50、下移约 15。
GATE_BLIND_PROMPT_PC = (778, 300)
# 难度倍率会改变首领结算分数。先达到目标，再用成绩页核对本局实际分数。
SCORE_TARGET = 18000
# 劫烧 ×1.75 减负实测在第 17 层击败首领后为 14000；入口预估为 15400。
# 只接受明确的分值，并在额外房间及成绩页再次核对同一分数。
REDUCED_CLEAR_SCORES = (14000, 15400)
MAX_FLOOR_DEFEATS = 3


@dataclass
class FloorRetry:
    defeats: int = 0
    started: float | None = None
    tip_closed: bool = False
    requested: bool = False
    continued: bool = False
    hud: tuple | None = None
    last_status: dict = field(default_factory=dict)


def retry_button(items, text, *, require_score=True):
    """入场动画中双按钮足以接管等待，实际点击还要在同一帧确认得分标题。"""
    if "是否放弃" in text or "当前挑战进度" in text:
        return None
    if require_score and not _find_text(items, "^挑战得分$", [690, 310, 295, 145]):
        return None
    left = _find_text(items, "^重新挑战本层$", [700, 600, 290, 110])
    right = _find_text(items, "^直接结算$", [990, 600, 290, 110])
    if (left and right and 700 <= left["box"][0] <= 888 and right["box"][0] >= 990
            and left["box"][0] + left["box"][2] < right["box"][0]):
        return left
    return None


def retry_continue_button(items, text):
    """重打可能先弹出进度页。仅允许点击独立于左侧结算按钮的继续挑战。"""
    if "当前挑战进度" not in text or any(t in text for t in ("重新挑战本层", "挑战得分", "是否放弃")):
        return None
    left = _find_text(items, "^直接结算$", [0, 420, 900, 300])
    right = _find_text(items, "^继续挑战$", [630, 420, 650, 300])
    if left and right and left["box"][0] + left["box"][2] < right["box"][0]:
        return right
    return None


def pipeline():
    return {
        "乐土自动-OCR": {"recognition": "OCR", "expected": [".+"], "post_delay": 0},
        "乐土自动-门": {"recognition": "NeuralNetworkDetect", "model": "best.onnx", "expected": list(range(25)), "roi": [0, 0, 1280, 720], "post_delay": 0},
        "乐土自动-刷新门": {"recognition": "TemplateMatch", "template": ["自动战斗识别/窈窕谍影/战后刷新门.png"], "roi": [985,450,125,120], "threshold": .72, "post_delay": 0},
        "乐土自动-执行": {"action": {"type": "Custom", "param": {"custom_action": "ElysianRun"}}, "next": [], "pre_delay": 0, "post_delay": 0},
        "乐土自动-暂停": {"action": {"type": "Custom", "param": {"custom_action": "ElysianPause"}}, "next": [], "pre_delay": 0, "post_delay": 0},
    }


class RunHalt(Exception): pass


TRIAL_RESULTS = {"试跑已进店", "试跑未进店"}


def normalize_stage_text(text):
    """统一减负层的简繁体和 HUD 分隔符，供接管识别和运行时共用。"""
    return re.sub(r"抵[达達][层層][数數][-－—–一:：]?[减減][负負][层層]", "抵达层数-减负层", normalize(text))


def _gold_floor_frame(frame):
    """只在副本上保留楼层金字。数字区收紧色差，排除摇动的树叶。"""
    frame = frame.copy()
    region = frame[12:36, 92:219]
    delta = np.abs(region.astype(np.int16) - (138, 209, 254)).max(axis=2)
    limit = np.where(np.arange(92, 219) >= 171, 10, 15)
    region[:] = np.where((delta < limit)[:, :, None], 230, 20)
    return frame


def _floor_label_in(context, frame, roi, expected):
    node = "乐土自动-楼层复核"
    result = context.run_recognition(node, frame, {node: {
        "recognition": "OCR", "only_rec": True, "roi": roi,
        "expected": ["^" + expected + "$"], "threshold": .9,
    }})
    if result and result.hit:
        for row in result.filtered_results:
            label = normalize(row.text)
            if re.fullmatch(expected, label):
                return label
    return None


def recover_floor_hud(context, frame, rows):
    """金色背景可能令全屏 OCR 完全漏掉楼层。仅接受同一帧两个区域一致的实读值。"""
    if (getattr(frame, "shape", None) != (720, 1280, 3) or read_floor(rows)
            or not read_score(rows) or not any(
                280 <= x <= 470 and 610 <= y <= 674 and re.fullmatch(r"\d{1,5}/[1-9]\d{2,4}", normalize(r["text"]))
                for r in rows for x, y, _, _ in [r["box"]])):
        return rows
    text = normalize_stage_text("".join(r["text"] for r in rows))
    if stage_pause_page(text) or any(w in text for w in (
            "选择刻印", "结算", "挑战结束", "战斗失败", "重新挑战", "当前挑战进度", "抵达层数-减负层")):
        return rows
    # 数字单独裁剪时，8/17 会被读成 8717。第二次识别保留「层数」和完整分隔符。
    # 不借此推断首领通关、额外房间、减负状态或结算资格。
    masked = _gold_floor_frame(frame)
    roi = [96, 14, 122, 21]
    whole = _floor_label_in(context, masked, roi, r"抵达层数[-一:：]([89]|1[0-6])/1[78]")
    if not whole:
        return rows
    label = whole[len("抵达层数-"):]
    width = 81 if len(label) == 4 else 88
    if not _floor_label_in(context, masked, [130, 14, width, 21], r"层数[-一:：]" + label):
        return rows
    return [*rows, {"text": "抵达层数-" + label, "box": roi}]


def _find_text(items, pattern, roi=None):
    for item in items:
        x, y, w, h = item["box"]
        if roi and not (roi[0] <= x+w/2 <= roi[0]+roi[2] and roi[1] <= y+h/2 <= roi[1]+roi[3]):
            continue
        if re.search(pattern, normalize(item["text"])):
            return item
    return None


def read_keyboard_energy(items):
    """只读纯键盘血条右下角的当前值/上限，不用生命、助战充能或残缺数字猜能量。"""
    values = set()
    for item in items:
        x, y, w, h = item["box"]
        if not (765 <= x + w/2 <= 850 and 685 <= y + h/2 <= 718):
            continue
        match = re.fullmatch(r"(\d{1,3})[/／](\d{3})", normalize(item["text"]))
        if match:
            current, maximum = map(int, match.groups())
            if current <= maximum and maximum >= 100:
                values.add((current, maximum))
    return values.pop() if len(values) == 1 else (None, None)


def read_keyboard_sp(items):
    return read_keyboard_energy(items)[0]


def story_controls(items, text):
    """关内与接管入口共用两侧顶栏识别。正文可能含「选择刻印」。"""
    if "抵达层数" in text or _find_text(items, r"^\d+/\d+$", [0, 600, 400, 120]):
        return False
    if not _find_text(items, "跳过", [1000, 0, 280, 100]):
        return False
    return bool(_find_text(items, "历史", [0, 0, 400, 90]) or (
        _find_text(items, "隐藏", [0, 0, 185, 90]) and _find_text(items, "自动", [975, 0, 305, 90])
    ))


def stage_pause_page(text):
    return all(word in text for word in ("战况报告", "状态列表", "往世乐土"))


def owned_signet_page(items):
    """列表标题与实际刻印分开核对，左侧流派名漏读时可用已获专属标题。"""
    if not _find_text(items, "^刻印列表$", [450, 0, 380, 95]):
        return False
    return any(
        70 <= row["box"][1] <= 610 and (
            "的刻印" in row["text"] or (
                155 <= row["box"][0] <= 300 and re.search(r"的祝福[+]?($|专属)", normalize(row["text"]))
            )
        ) for row in items
    )


def _write_snapshot(path, data):
    # 进程中断时保留上一份完整记录，避免读到只写了一半的 JSON。
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    # Windows 读者短暂占用目标时，复用已写好的临时文件。最后一次失败照常上抛。
    for delay in (.05, .1, .2):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            time.sleep(delay)
    tmp.replace(path)


def low_score_matches(score, difficulty):
    """新局实际核对过的难度才可启用低分通关。兼容 17 层实得分与入口预估分。"""
    if not isinstance(difficulty, str) or difficulty not in DIFFICULTIES or type(score) is not int:
        return False
    return 0 < score < SCORE_TARGET and score in (int(float(difficulty) * base) for base in (8000, 8800))


def pending_settlement(path, role, variant):
    """仅接受相同角色、流派的近期完整结算记录。残缺记录不影响正常接管。"""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        saved = record["state"]
        score = record["score"]
        difficulty = record.get("verified_difficulty", "")
        if (not isinstance(saved, dict) or type(score) is not int or not isinstance(difficulty, str)
                or (difficulty and difficulty not in DIFFICULTIES)):
            return None
        legacy_reduced = not difficulty and score in REDUCED_CLEAR_SCORES
        low_clear = (low_score_matches(score, difficulty)
                     and saved.get("role_verified") is True and saved.get("build_verified") is True)
        if (0 <= time.time() - record["requested_at"] < 600
                and isinstance(record["result_seen"], bool)
                and (saved["role"], saved["variant"], saved["floor"]) == (role, variant, 18)
                and saved["total"] in (17, 18) and saved["trial"] is False
                and (score >= SCORE_TARGET or legacy_reduced or low_clear)):
            return record
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        pass
    return None


def settlement_matches(items, text, score, verified_difficulty=""):
    """分数须在成绩栏。难度可见时不能与战前核实的倍率冲突，减负还要核对到达层数。"""
    if (type(score) is not int or "点击空白处关闭界面" not in text
            or not _find_text(items, f"^{score}$", [1000, 180, 280, 150])):
        return False
    if verified_difficulty:
        if not isinstance(verified_difficulty, str) or verified_difficulty not in DIFFICULTIES:
            return False
        visible = {key for key, title in DIFFICULTIES.items()
                   if _find_text(items, f"^{title}$", [560, 205, 275, 112])}
        if visible and visible != {verified_difficulty}:
            return False
    confirmed = score >= SCORE_TARGET or low_score_matches(score, verified_difficulty)
    if "挑战结束减负战斗" not in compare_key(text):
        return confirmed and "挑战成功" in text
    return ((confirmed or (not verified_difficulty and score in REDUCED_CLEAR_SCORES))
            and "到达层数" in text and "挑战积分" in text
            and bool(_find_text(items, "^18$", [355, 210, 185, 100])))


def initial_exclusive_role(rows):
    """只用不同的专属标题交叉核对装甲，不采信正文、单卡或归属冲突的候选。"""
    titles = {signet_key(row["text"]) for row in rows
              if re.search(r"的祝福\+?(?:专属)?$", normalize(row["text"]))}
    if len(titles) < 2:
        return None
    matches = {}
    for role, data in CHARACTER_PROFILES.items():
        for profile in data["variants"].values():
            plan = profile.get("signet_plan", {})
            for name in (profile.get("requires_signet", ""), *plan.get("exclusive", [])):
                key = signet_key(name)
                if key and key in titles:
                    matches.setdefault(role, set()).add(key)
    if len(matches) == 1:
        role, known = next(iter(matches.items()))
        if len(known) >= 2:
            return role
    return None


def matches_armor(text, expected):
    """允许同一行带等级或前缀，只认最长的完整装甲名，避免真理之律者误用理律。"""
    label = compare_key(text).replace("x", "")
    candidates = set()
    for name, data in CHARACTER_PROFILES.items():
        for variant in data["variants"].values():
            for alias in (name, *variant.get("aliases", [])):
                key = compare_key(alias).replace("x", "")
                if key and key in label:
                    candidates.add((len(key), name))
    if not candidates:
        return False
    longest = max(candidates)[0]
    return {n for size, n in candidates if size == longest} == {expected}
TRIAL_STALL_TEXT = r"^(?:[Rr])?(?:进入|打开|访问)?(?:菲[莉利]丝的?)?(?:猫猫)?商店$"


class ElysianRun(CustomAction):
    trial_results = TRIAL_RESULTS

    def __init__(self, stop_event, report, preview, root):
        super().__init__()
        self.stop_event, self.report, self.preview = stop_event, report, preview
        self.root = Path(root)
        self.state = RunState()
        self.verified_difficulty = self.start_difficulty = ""
        self.final_clear = self.final_gate_clicked = self.final_exit = False
        self.clear_score = None
        self.settlement_requested = self.settlement_result_seen = False
        self.boss_entry_score = self.extra_room_score = None
        self._recovery = None
        self.check_pause_tries = self.check_pause_at = 0
        self.reduced_run = False
        self.resume_identity = None
        self.story_attempts = 0
        self.motion = ElysianPanelAction(stop_event, report, preview)
        self.combat = self.new_combat()
        self.retry = FloorRetry()
        self.combat_score = None
        self.score_wait_until = 0.
        self.prompt_missing = 0
        self.enter_recovery = 0
        self.shop_passing = False
        self.shop_done = False
        self.shop_pending = None
        self.shop_seen = set()
        self.shop_exit_steps = self.shop_steps = self.shop_returns = 0
        self.merchant_attempts = self.merchant_steps = self.merchant_lost = 0
        self.merchant_wait_until = 0.
        self.inventory = ShopInventory()
        self.shop_retries = set()
        self.shop_unchanged = 0
        self.shop_revealed_sale = False
        self.owned_reads = 0
        self.checked_owned = False
        self.resume_shop_attempts = 0
        self.wolf_immunity_reads = 0
        self.await_reward_until = 0.
        self.shop_gate_seen_at = 0.
        self.trial_shop_floor = self.trial_departure = None
        self.trial_panel_retry = 0
        self.reset_steering()
        self.shop_read_misses = self.shop_click_misses = self.choice_misses = 0
        self.signet_preview, self.signet_waits = (), 0
        self.output = None

    def new_combat(self):
        return CharacterCombat(self.stop_event, dragon_trace=self.trace_dragon,
                               helia_trace=self.trace_helia, peregrine_trace=self.trace_peregrine)

    def stopped(self): return self.stop_event.is_set() or self.context.tasker.stopping

    def profile(self):
        """当前角色档案；run() 已校验角色与流派，流程内只负责取用。"""
        return CHARACTER_PROFILES[self.state.role]["variants"][self.state.variant]

    def required_signet(self):
        """本流派的必需专属刻印，替代原先写死的华裳。"""
        return self.profile()["requires_signet"]

    def capture(self):
        image = self.context.tasker.controller.post_screencap().wait().get()
        if image is None: raise RunHalt("游戏截图失败，请检查控制器连接")
        self.frame = image
        self.preview(image)
        return image

    def read(self):
        self.capture()
        result = self.context.run_recognition("乐土自动-OCR", self.frame)
        self.items = [{"text": r.text, "box": list(r.box)} for r in result.all_results] if result and result.hit else []
        if self.state.trial:
            self.recheck_floor_label()
        else:
            self.items = recover_floor_hud(self.context, self.frame, self.items)
        self.text = normalize_stage_text("".join(r["text"] for r in self.items))
        return self.text

    def recheck_saved_hud(self, path, rows):
        with Image.open(path) as image:
            if image.size != (1280, 720):
                return rows
            frame = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
        return recover_floor_hud(self.context, frame, rows)

    def recheck_floor_label(self):
        for item in self.items:
            x, y, width, _ = item["box"]
            if not (85 <= x <= 115 and 5 <= y <= 30):
                continue
            text = normalize(item["text"])
            # 亮背景下全屏框可能截掉分母的首位或末位，复核时要求楼层数字一致。
            short = re.fullmatch(r"抵达层数[-一]?(\d)/(?:1|7|8)", text)
            if short:
                label = _floor_label_in(self.context, self.frame, [171, 14, 40, 20], short[1] + r"/1[78]")
                if label:
                    item["text"] = "抵达层数-" + label
                return
            # 背景会盖住斜杠或让横线读成 1。已有完整读数时，仅在已确认
            # 的商店路线复核疑似多出的十位；不能把真正的高层截成低层。
            extra = re.fullmatch(r"抵达层数1([4-9])/(1[78])", text)
            if extra:
                if (width > 111 or self.trial_shop_floor != int(extra[1])
                        or self.state.floor not in (self.trial_shop_floor - 1, self.trial_shop_floor)):
                    return
            elif (not re.fullmatch(r"抵达层数[-一]?[0-9A-Za-z/%％]{0,7}", text)
                  or read_floor(self.items)):
                continue
            # 只在截图副本上提取 HUD 的金色笔画。数字区收紧色差，排除摇动的树叶。
            if getattr(self.frame, "shape", ()) != (720, 1280, 3):
                return
            frame = _gold_floor_frame(self.frame)
            whole = _floor_label_in(self.context, frame, [96, 14, 122, 21], r"抵达层数[-一][1-9]/1[78]")
            if not whole:
                return
            label = whole[-4:]
            if extra and label != extra[1] + "/" + extra[2]:
                return
            if _floor_label_in(self.context, frame, [171, 14, 40, 20], label):
                item["text"] = "抵达层数-" + label
            return

    def hit(self, name):
        result = self.context.run_recognition(name, self.frame)
        return result if result and result.hit else None

    def arena(self):
        """战斗中判定：优先看「战斗中」模板，其次血量 HUD，最后排除普攻键禁用态。

        「战斗中」模板在桌面端实测可命中（0.94），命中即可确认还在战斗；
        血量 OCR 在低血量/特效遮挡时会读成没有斜杠的串（如 "1366"），
        不能单独作为必要判据，否则燃血角色会把战斗画面判成非战斗。
        禁用态模板命中 = 战后/脱战；减负层选完刻印后直接出传送门，按导航处理。
        """
        if "抵达层数-减负层" in self.text:
            return False
        # 「战斗中」模板在桌面端同样能命中（实测 0.94），命中即可确认还在战斗，
        # 不必再依赖血量 OCR——血量文本在低血量/特效遮挡时会读成没有斜杠的串。
        if not self.hit("战斗逻辑-战斗中"):
            # 血量要允许个位数：浮生·渡尘之羽靠燃血作战，血量常被压到 1/13658，
            # 旧写法要求两侧至少两位，会把满屏战斗画面判成非战斗而转去找门。
            hud = bool(self.find(r"^\d{1,5}/\d{1,5}$", [296, 620, 165, 42])) or bool(self.hit("角色战斗-生命HUD"))
            if not hud:
                return False
        if self.hit("角色战斗-战后禁用"):
            return False
        return True

    def find(self, pattern, roi=None):
        return _find_text(self.items, pattern, roi)

    def click(self, x, y, delay=.45, *, hold=0):
        if self.stopped(): return False
        # 桌面端键鼠方案下游戏不主动唤出光标，PostMessage 形式的点击对 3D 场景 HUD
        # （如左上角暂停键）无效；与 swipe 保持一致，先按住 Alt 再点，安卓端恒为 False。
        held = DesktopInput.hold(self.context)
        try:
            controller = self.context.tasker.controller
            # Wine 下过短的鼠标事件可能跨不过一帧，商店与重试按钮需要延长按下时间。
            if hold and DesktopInput.available(self.context):
                if not controller.post_touch_down(int(x), int(y)).wait().succeeded:
                    raise RunHalt("点击按下失败")
                try:
                    self.stop_event.wait(hold)
                finally:
                    if not controller.post_touch_up().wait().succeeded:
                        raise RunHalt("点击未能松开")
            elif not controller.post_click(int(x), int(y)).wait().succeeded:
                raise RunHalt("触摸点击失败，已停止")
        finally:
            DesktopInput.release(self.context, held)
        self.stop_event.wait(delay)
        return True

    def click_text(self, pattern, roi=None, delay=.45, *, hold=0):
        item = self.find(pattern, roi)
        if item:
            x, y, w, h = item["box"]
            return self.click(x+w/2, y+h/2, delay, hold=hold) if hold else self.click(x+w/2, y+h/2, delay)
        return False

    def keyboard_layout(self):
        # 纯键盘资源的 Alt 节点被覆盖为 DoNothing。再核对 I、F，避免影响自定义键位。
        def binding(name):
            node = self.context.get_node_data("角色战斗-按键-" + name) or {}
            action = node.get("action")
            param = action.get("param", {}) if isinstance(action, dict) else node
            return param.get("key")
        if not DesktopInput.available(self.context):
            return False
        return binding("ultimate") in (73, [73]) and binding("elysian_support") in (70, [70])

    def select_with_hint(self, y):
        # 仅使用同一行实际显示的快捷键，不从识别到的卡片数量推算序号。
        hint = self.find(r"(?i)^LShift\+[123]$", [510, y-46, 125, 44])
        if not hint or self.stopped():
            return False
        controller = self.context.tasker.controller
        try:
            if not controller.post_key_down(160).wait().succeeded:
                raise RunHalt("刻印快捷键 Shift 按下失败")
            if self.stop_event.wait(.06) or self.stopped():
                return False
            if not controller.post_click_key(ord(normalize(hint["text"])[-1])).wait().succeeded:
                raise RunHalt("刻印快捷键选择失败")
        finally:
            if not controller.post_key_up(160).wait().succeeded:
                raise RunHalt("刻印快捷键 Shift 松开失败")
        self.stop_event.wait(.3)
        return True

    def keyboard_confirm(self):
        if self.stopped():
            return False
        if not self.context.tasker.controller.post_click_key(73).wait().succeeded:
            raise RunHalt("键盘确认失败")
        self.stop_event.wait(.6)
        return True

    def swipe(self, x1, y1, x2, y2, ms=250):
        if self.stopped(): return
        held = DesktopInput.hold(self.context)  # 桌面端靠 Alt+拖动转视角，安卓端恒为 False
        try:
            if not self.context.tasker.controller.post_swipe(x1, y1, x2, y2, ms).wait().succeeded:
                raise RunHalt("滑动输入失败")
        finally:
            DesktopInput.release(self.context, held)
        self.stop_event.wait(.3)

    def score_reward_pending(self, observed):
        """击杀得分会早于图标禁用。只短暂停手，不把得分变化当作通关。"""
        if self.state.variant not in ("elysian_coraliedragon", "elysian_bianli", "elysian_huashang",
                                      "elysian_heliareborn", "elysian_peregrinesword"):
            return False
        now = time.monotonic()
        if "当前层数已保存" in self.text:
            # 读不到同层初始分数也要停手，等待战后按钮或刻印出现。
            self.score_wait_until = now + 7
        if observed and observed[0] == self.state.floor:
            score = read_score(self.items)
            if score is not None and (self.combat_score is None or score > self.combat_score):
                if self.combat_score is not None:
                    self.score_wait_until = now + 7
                self.combat_score = score
        return now < self.score_wait_until

    def trace_peregrine(self, action, reason, hud, capacity):
        """保存同帧出招依据和必杀反馈，便于与控制器日志对齐。"""
        if not self.output:
            return
        row = {"at": time.time(), "floor": self.state.floor, "action": action,
               "reason": reason, "capacity": capacity}
        if hud is not None:
            row.update(hp=round(float(hud.hp), 4), sp=round(float(hud.sp), 4),
                       weapon=bool(hud.weapon), ultimate=bool(hud.ultimate),
                       dodge=bool(hud.dodge), dodge_ready=bool(hud.dodge_ready),
                       attack=bool(hud.attack), sword_stacks=hud.sword_stacks)
            self.retry.last_status.update(hp=row["hp"], sp=row["sp"], at=row["at"],
                                          sword_stacks=row["sword_stacks"])
        with (self.output / "peregrine.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(row) + "\n")

    def trace_helia(self, action, hud):
        """记录按键依据和动作后读数，实际回血需结合后续生命变化核对。"""
        if not self.output:
            return
        row = {"at": time.time(), "floor": self.state.floor, "action": action,
               "hp": round(float(hud.hp), 4) if hud else None,
               "sp": round(float(hud.sp), 4) if hud else None, "ready": bool(hud and hud.ready)}
        if hud:
            self.retry.last_status.update(hp=row["hp"], sp=row["sp"], at=row["at"])
        with (self.output / "helia.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(row) + "\n")

    def trace_dragon(self, action, hud):
        """记录出招依据，便于和控制器按键及技能演出逐帧对照。"""
        if not self.output:
            return
        row = {"at": time.time(), "floor": self.state.floor, "action": action,
               "flames": hud.flames if hud else None, "ultimate": bool(hud and hud.ultimate),
               "hold": bool(hud and hud.hold), "weapon": bool(hud and hud.weapon)}
        with (self.output / "dragon.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(row) + "\n")

    def save(self, picture=False):
        if not self.output: return
        data = self.state.to_dict()
        data["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if picture and getattr(self, "frame", None) is not None:
            name = f"{time.time_ns()}-floor{self.state.floor}.png"
            Image.fromarray(self.frame[:, :, ::-1]).save(self.output / name)
            frame_name = name.replace(".png", ".json")
            _write_snapshot(self.output / frame_name, getattr(self, "items", []))
            self.last_frame = frame_name
        data.update(last_frame=getattr(self, "last_frame", None), pid=os.getpid(),
                    floor_defeats=self.retry.defeats, start_difficulty=self.start_difficulty,
                    settlement_requested=getattr(self, "settlement_requested", False))
        _write_snapshot(self.output / "state.json", data)

    def phase(self, name, detail=""):
        if name != "战斗" and not self.combat.release(self.context):
            raise RunHalt("退出战斗时未能松开普攻，请检查游戏输入")
        changed = name != self.state.phase
        self.state.phase = name
        msg = f"第 {self.state.floor or '?'} / {self.state.total} 层 · {name}" + (f" · {detail}" if detail else "")
        if msg != getattr(self, "last_message", ""):
            # UI 消息本身会跑一次 Maa 任务。连续走步只更新文件，保留阶段切换提示。
            if changed or name not in {"靠近传送门", "靠近门框", "对准传送门", "转动视角找门", "绕开商店"}:
                self.report(msg)
            self.last_message = msg
            with (self.output / "events.log").open("a", encoding="utf-8") as log:
                log.write(time.strftime("%H:%M:%S ") + msg + "\n")
        self.save(changed)

    def detect_gates(self):
        result = self.context.run_recognition("乐土自动-门", self.frame)
        return result.raw_detail.get("all", []) if result else []

    def reset_steering(self):
        self.last_gate = None
        self.gate_sidestepped = False
        self.turn_only_gates = set()
        self.gate_rechecks = 0
        self.gate_detours = 0
        self.gate_scan = False
        self.turned_to_gate = False
        self.frame_backsteps = 0
        self.last_missing_frame = None
        self.peek_steps = 0
        self.stalled = self.opening_reads = 0
        self.last_prompt_name = None
        self.unnamed_prompt_frame = None
        self.reset_panel()

    def reset_panel(self, *, keep_attempts=False):
        self.panel_cards = {}
        self.panel_since = None
        if not keep_attempts:
            self.panel_attempts = 0

    def forget_gate(self):
        """失去目标后重新取证，不刷新本层路线、绕障和交互预算。"""
        self.target = self.frame_target = self.last_gate = None
        self.state.target = ""
        self.last_prompt_name = self.unnamed_prompt_frame = None
        self.last_missing_frame = None
        self.lost_frames = self.frame_lost = self.prompt_missing = 0
        self.stalled = self.opening_reads = 0
        self.turned_to_gate = False

    def approach(self, label, cx, width, named):
        """按同一目标的横向误差和大小决定下一步。对准无效时改用横移。"""
        error = cx - 640
        # 远处未展开的门通常成组出现，人物会遮挡最中间的门框。先靠近到能读出
        # 门名的距离，避免对着左右相邻的两个门来回修正。
        tolerance = 185 if not named and width <= 55 else 100
        # 单扇门没有左右门标交替遮挡的问题。键盘只按 W，不会把 dx 转成横移；
        # 远处偏 120 像素时直接直走，到门口已偏出交互范围。先转正再走。
        single = (not named and not self.state.trial and self.frame_target
                  and len(self.frame_target) == 1 and MoveInput.available(self.context))
        if single:
            tolerance = 68
        if self.state.trial and label != "商店摊位":
            # 多个未展开锚点经常被人物交替挡住，先接近整组再区分。
            tolerance = 215 if not named else (135 if width < 115 else 100)
        gain = .32 if named else .23
        # 键盘最短横移也可能跨过门标。只记住本层发生过冲的具名门，
        # 改用较小的视角修正，避免每次前进后再次左右横跳。
        if self.gate_sidestepped and self.last_gate and self.last_gate[0] == label:
            previous = self.last_gate[1]
            if named and previous * error < 0 and abs(error) >= max(90, abs(previous)):
                self.turn_only_gates.add(label)
        if label in self.turn_only_gates:
            tolerance = 64
            gain *= .7
        elif self.gate_sidestepped and MoveInput.available(self.context):
            tolerance = min(tolerance, 90)
            gain *= .7
        blocked_turn = False
        if self.last_gate and self.last_gate[0] == label:
            _, old_error, old_width = self.last_gate
            if abs(error) > tolerance:
                overshoot = old_error * error < 0 and abs(old_error) > tolerance
                if overshoot:
                    gain *= .5
                progress = not overshoot and abs(old_error) - abs(error) >= 15
            else:
                progress = abs(old_error) > tolerance or width > old_width + max(3, old_width * .05)
            self.stalled = 0 if progress else self.stalled + 1
            # 门前改道时，游戏有时锁住视角。连续两次都看见邻门提示，且转向
            # 几乎没改变目标位置，先短移半步，避免反复拖动后一次横移跨过目标。
            blocked_turn = (named and self.turned_to_gate and self.gate_detours >= 2
                            and self.last_prompt_name and self.last_prompt_name != label
                            and 100 < abs(error) <= 300 and abs(error - old_error) <= 12
                            and not self.gate_sidestepped and not self.state.trial
                            and MoveInput.available(self.context))
        else:
            self.stalled = 0
        self.last_gate = (label, error, width)
        self.shop_passing = False
        self.turned_to_gate = False
        if blocked_turn:
            self.phase("横移对准传送门", f"转向后仍在{self.last_prompt_name}门前，短步靠近{label}")
            self.motion.walk(self.context, 76 if error > 0 else -76, .25, dy=0)
            self.gate_sidestepped = True
            self.nav_steps += 1
            self.stop_event.wait(.25)
            return
        if self.stalled >= 3:
            if self.nav_recoveries >= 4:
                raise RunHalt("传送门位置连续无变化，已停止并保存现场")
            self.nav_recoveries += 1
            self.phase("绕开障碍", f"{label}，横移后重选目标（{self.nav_recoveries}/4）")
            direction = (1 if error > 0 else -1) if abs(error) > 60 else (1 if self.nav_recoveries % 2 else -1)
            self.motion.walk(self.context, direction * 76, .55, dy=0)
            self.target = self.frame_target = self.last_gate = None
            self.state.target = ""
            self.stalled = self.lost_frames = 0
            return
        if abs(error) > tolerance:
            self.turned_to_gate = True
            self.phase("对准传送门", f"{label}，偏移 {int(error)}")
            delta = max(-150, min(150, int(error * gain)))
            self.swipe(760, 301, 760 + delta, 301, 200)
            return
        # 键盘前进时没有摇杆的横向分量。门已展开且偏离中心时先短按 A/D，
        # 重新拍照后再前进，避免 W 从两门中间穿过。两次前进间只修正一次。
        if (self.state.trial and label != "商店摊位" and 65 <= abs(error) <= tolerance
                and not self.gate_sidestepped and MoveInput.available(self.context)
                and (named or any(abs(g["box"][0] + g["box"][2]/2 - cx) < 3
                                  for g in red_portals(self.frame)))):
            self.phase("横移对准传送门", f"{label}，偏移 {int(error)}")
            self.motion.walk(self.context, 76 if error > 0 else -76, .28, dy=0)
            self.gate_sidestepped = True
            self.nav_steps += 1
            self.stop_event.wait(.25)
            return
        self.gate_sidestepped = False
        self.phase("靠近传送门" if named else "靠近门框", f"{label}，第 {self.nav_steps+1} 步")
        duration = .25 if named and width >= 100 else .6
        if single and (width >= 70 or self.frame_target[0]["box"][3] >= 180):
            duration = .3
        if self.state.trial and label != "商店摊位" and width < 98:
            duration = .86 if named else 1.05
        self.motion.walk(self.context, int(error * .35), duration)
        self.nav_steps += 1
        self.stop_event.wait(.25)

    def frame_obscured(self, detections):
        """门框转到人物身后时先让出视线，避免丢掉刚对好的朝向。"""
        if not self.frame_target or not self.last_gate:
            return False
        label, error, width = self.last_gate
        if label != "待展开" or width > 90 or abs(error) > 250:
            return False
        # 仅信任模型看见的门框。转向后预期门在中央，直走后仍在原横坐标附近。
        if not any(r.get("cls_index") in (8, 9) and r.get("score", 0) >= .5
                   and abs(r["box"][0] + r["box"][2]/2 - 640 - error) < 2
                   for r in self.frame_target):
            return False
        expected = 640 if self.turned_to_gate or abs(error) > 185 else 640 + error
        return any(r.get("cls_index") == 0 and r.get("score", 0) >= .5
                   and r["box"][0] <= expected <= r["box"][0] + r["box"][2]
                   for r in detections)

    def peek_past_character(self, detections):
        if self.peek_steps >= 2 or not self.frame_obscured(detections):
            return False
        error = self.last_gate[1]
        self.phase("横移复核门框", "人物遮住已确认的门框，保留当前视角")
        self.motion.walk(self.context, -76 if error >= 0 else 76, .45, dy=0)
        self.peek_steps += 1
        self.nav_steps += 1
        self.frame_target = self.last_gate = None
        self.frame_lost = self.stalled = 0
        return True

    def follow_lost_frame(self, gates):
        """远门被角色遮住时保持朝向。没有遮挡证据时，不能按旧坐标连走三步。"""
        if not self.frame_target:
            return False
        obscured = self.frame_obscured(gates)
        if not self.state.trial and not obscured:
            if self.frame_lost:
                return False
            # 已靠近大门框且上一步前进过，突然丢失很可能刚越过门，先退半步复拍。
            near = any(g["box"][2] >= 90 or g["box"][3] >= 190 for g in self.frame_target)
            if near and not self.turned_to_gate and self.frame_backsteps < 2:
                self.phase("复核近门位置", "近处门框消失，短步后退重新识别")
                self.motion.walk(self.context, 0, .25, dy=76)
                self.frame_backsteps += 1
                self.nav_steps += 1
                self.forget_gate()
                return True
        elif self.frame_lost >= 3:
            return False
        self.phase("保持接近方向", "门框暂时消失，短步复核")
        self.motion.walk(self.context, 0, .6 if obscured or self.state.trial else .3)
        self.frame_lost += 1
        self.nav_steps += 1
        return True

    def reset_attempt(self, from_shop_gate=False):
        """换层或同层重打时刷新计时和导航。角色、刻印、商店记录均属于整局。"""
        self.target = self.frame_target = None
        self.state.target = ""
        self.nav_steps = self.turns = self.nav_recoveries = self.nav_started = 0
        self.lost_frames = self.frame_lost = self.prompt_missing = 0
        self.wolf_immunity_reads = self.peace_since = 0
        self.reset_steering()
        self.battle_finished = from_shop_gate
        self.combat_score = read_score(self.items)
        self.score_wait_until = self.await_reward_until = self.shop_gate_seen_at = 0.
        self.active_hud_frames = self.wait_stuck = 0
        self.floor_since = self.progress_at = time.monotonic()
        self.check_pause_tries = self.check_pause_at = 0
        self.gate_pause_used = False
        self.gate_recovery_phase = None
        self.enter_attempts = self.enter_failure_reads = self.enter_recovery = 0
        self.combat.recent_actions.clear()
        self.combat.ultimate_at.clear()

    def update_floor(self):
        observed = read_floor(self.items)
        if not observed or (self.state.trial and observed[1] not in (17, 18)):
            self.floor_candidate=None
            return
        if observed:
            floor, total = observed
            # 特效遮住十位数字时，17/17 会被读成 7/17；同一局楼层不会倒退。
            if self.state.floor and not self.state.floor <= floor <= self.state.floor+1:
                self.floor_candidate=None
                return
            if 1 <= total <= 22 and 1 <= floor <= total+1:
                if floor == self.state.floor:self.floor_candidate=None
                if floor != self.state.floor:
                    if getattr(self, 'floor_candidate', None) != observed:
                        self.floor_candidate=observed
                        self.floor_candidate_reads=1
                        return
                    self.floor_candidate_reads += 1
                    if self.floor_candidate_reads < 2:return
                if floor == 17 and total in (17, 18) and self.boss_entry_score is None:
                    # 保留首次有效分数。战后暂停出招时 combat_score 会被更新，不能用作战前基线。
                    self.boss_entry_score = read_score(self.items) or None
                if self.final_clear and self.final_gate_clicked and floor > 17:
                    # 劫烧减负低于普通门槛，进入额外房间后还要复核同一局的得分。
                    score = read_score(self.items)
                    if (floor == 18 and total in (17, 18)
                            and self.state.role_verified and self.state.build_verified
                            and (score == self.clear_score or (score is None and self.clear_score >= SCORE_TARGET))):
                        self.final_exit = True
                if floor != self.state.floor:
                    if (self.state.trial and not self.state.floor and not self.state.role_verified
                            and 3 < floor <= TRIAL_LAST_FLOOR):
                        # 第三层以后的试跑重启只允许寻找当前房间的摊位，不能误出商店门。
                        self.trial_shop_floor = floor
                    # 商店加载时暂停按钮、血条会先于禁用图标出现。沿用已交互的门名，
                    # 仍允许后续连续的可战斗画面纠正一次错误识别。
                    from_shop_gate = (self.enter_pending == self.state.floor
                                      and self.state.target == "商店" and floor == self.state.floor + 1)
                    if not self.state.floor and not self.reduced_run and not self.state.trial:
                        self.resume_identity = hud_identity(self.items)
                    self.state.floor, self.state.total = floor, total
                    self.reset_attempt(from_shop_gate)
                    self.shop_done=False
                    self.shop_pending = None
                    self.inventory = ShopInventory()
                    self.shop_retries.clear()
                    self.shop_unchanged = 0
                    self.shop_exit_steps = self.shop_returns = 0
                    self.shop_seen = set()
                    self.shop_read_misses = self.shop_click_misses = 0
                    if not self.retry.requested:
                        self.retry = FloorRetry()
                    self.shop_steps=0;self.shop_passing=False
                    self.merchant_attempts = self.merchant_steps = self.merchant_lost = 0
                    self.merchant_wait_until = 0.
                    self.phase("进入楼层")
                if self.enter_pending is not None and floor != self.enter_pending:
                    self.enter_pending = None
                    self.enter_attempts = self.enter_failure_reads = 0
                    self.phase("进门成功")

    def initial_signet_stage(self):
        return self.state.floor == 1 or (not self.state.floor and getattr(self, "reduced_hud", False))

    def open_check_pause(self):
        """核对角色前只在关内 HUD 重试打开暂停，不因攻击键偶尔消失而重复点。"""
        now = time.monotonic()
        if now < self.check_pause_at:
            return
        if self.check_pause_tries >= 4:
            raise RunHalt("核对角色与刻印时 4 次未打开暂停，已停止并保留现场")
        self.check_pause_tries += 1
        self.check_pause_at = now + 2 ** self.check_pause_tries
        self.phase("检查本局", f"打开暂停菜单核对角色与{self.required_signet()}")
        self.click(43, 36)

    def sync_pause(self):
        self.check_pause_tries = self.check_pause_at = 0
        if self.final_exit:
            if not self.exit_verified():
                raise RunHalt("尚未核对本局角色、刻印、额外房间与积分，保留暂停现场")
            self.phase("结算深层序列", "已按要求进入任选英桀门，现在退出结算")
            if not self.click_text('放弃并结算',[200,570,500,150],.8):
                self.click_text('^战况报告$',[0,170,210,110])
            return
        self.phase("检查本局", "读取角色与已获刻印")
        if not self.state.role_verified:
            roles = [compare_key(n) for n in [self.state.role, *self.profile().get("aliases", [])]]
            if any(230 <= x + w/2 <= 1250 and 70 <= y + h/2 <= 220
                   and matches_armor(item["text"], self.state.role)
                   for item in self.items for x, y, w, h in [item["box"]]):
                self.state.role_verified = True
            elif "状态列表" in self.text and not any(role in compare_key(self.text) for role in roles) and self.find("状态列表", [220, 0, 900, 90]):
                raise RunHalt(f"状态列表中的角色不是{self.state.role}；请更换为当前适配角色")
            else:
                self.click_text("^状态列表$", [0, 320, 210, 380]); return
        if not self.state.build_verified or self.resume_identity:
            # 从当前刻印列表接管时可能已知专属，仍要核对同局来源。
            if not self.state.floor and not getattr(self, "reduced_hud", False):
                # 出生动画期间还没弹出初始专属；先恢复，等实际楼层/选刻印出现。
                if not self.click_text('^继续战斗$',[800,570,480,150],.6):self.click_text('^战况报告$',[0,170,210,110])
                return
            if "增益列表" not in self.text:
                self.click_text("^往世乐土$", [0, 90, 210, 120]); return
            plan = self.profile().get("signet_plan", {})
            required = self.required_signet()
            # 追忆之证的效果也会提到「戒律」「真我」等刻印。只按独立标题匹配，
            # 不在整段说明里搜索，避免把初始专属尚未出现误判成选错了流派。
            titles = set()
            for item in self.items:
                x, y, _, _ = item["box"]
                # 增益列表半透明，右侧未选的候选卡也会被读出。只核对前景标题的左边缘：
                # 1280×720 下体系名从 x≈250 开始，已获标题约 330，底层选卡从 510 以右开始。
                if not 220 <= x < 500 or y <= 70:
                    continue
                title = normalize(item["text"])
                key = signet_key(title)
                titles.add(key)
                if key in self.state.signet_families:
                    self.state.record(title)
            for name in dict.fromkeys([required] + list(FAMILY_MARKERS)
                                      + list(plan.get("exclusive", [])) + list(plan.get("cores", []))):
                if name and signet_key(name) in titles:
                    self.state.record(name)
            if self.initial_signet_stage() and not self.state.acquired and not any(
                    signet_key(marker) in titles for marker in KNOWN_SIGNETS):
                if time.monotonic() - self.floor_since > 45:
                    raise RunHalt("入场 45 秒仍未确认初始专属，已保留现场")
                self.phase("等待初始刻印", "尚未出现已获刻印，继续战斗等待专属选择")
                # “增益列表”是暂停菜单的子页，先点左上角返回关闭菜单；
                # 只有在“战况报告”页才存在“继续战斗”按钮。
                if self.find("^增益列表$", [220, 0, 260, 90]):
                    self.click_text("返回$", [0, 0, 210, 90], .6)
                elif not self.click_text("^继续战斗$", [800, 570, 480, 150], .6):
                    self.click_text("^战况报告$", [0, 170, 210, 110])
                return
            signature = normalize("".join(i["text"] for i in self.items if i["box"][0] > 220))
            # 能确认流派就不必为非必要刻印滚到列表末尾，避免重复检查拖慢接管。
            if not self.state.has(required) and signature != self.build_signature and self.build_scrolls < 12:
                self.build_signature = signature
                self.swipe(1100, 604, 1100, 290, 300); self.build_scrolls += 1; return
            if self.state.has(required):
                self.state.build_verified = True
                origin = resume_origin(self.output, self.state, self.resume_identity, required,
                                       shop_visits=self.state.shop_visits, recheck_hud=self.recheck_saved_hud)
                if origin:
                    source, self.reduced_run, self.verified_difficulty, previous_score = origin
                    if previous_score:
                        self.boss_entry_score = previous_score
                    if self.state.floor in self.state.shop_visits:
                        self.shop_done = True
                    self.phase("确认续接减负局" if self.reduced_run else "确认续接普通局",
                               f"核对楼层、得分、银币和刻印，原局记录 {source}")
                    if self.state.floor == 18 and self.low_clear(self.resume_identity[1]):
                        # resume_origin 已核对首领战、英桀门及进门后的 HUD。
                        # 返回战斗界面后仍须由 update_floor 再核对一次积分。
                        self.clear_score = self.resume_identity[1]
                        self.final_clear = self.final_gate_clicked = True
                        self.floor_since = time.monotonic()  # 复核时限不含滚动检查刻印的耗时。
                if (self.state.floor == 18 and not self.final_clear and not self.state.trial
                        and self.extra_room_score is None):
                    raise RunHalt("无法核对英桀门和额外房间积分，保留暂停现场")
                self.resume_identity = None
                self.phase("本局检查通过", f"{self.state.role} / {required}")
            else:
                raise RunHalt(f'未在已获刻印中确认{required}，不能执行{required}专属循环')
        if self.click_text("^继续战斗$", [800, 570, 480, 150], .6): return
        self.click_text("^战况报告$", [0, 170, 210, 110])

    def sync_owned(self):
        # 「当前刻印」仅在本局已经选过刻印时出现。只认标题位置，避免在效果正文里误认。
        self.owned_reads += 1
        if self.owned_reads > 4:
            raise RunHalt("无法核对当前刻印列表，保留现场")
        for item in self.items:
            x, y, _, _ = item["box"]
            title = normalize(item["text"])
            if 155 <= x <= 300 and 95 <= y <= 610 and len(title) <= 30 and (
                    re.search(r"的祝福[+]?($|专属)|[+]\d+$", title)
                    or signet_key(title) in self.state.signet_families):
                self.state.record(title)
        self.checked_owned = True
        self.state.build_verified = self.state.has(self.required_signet())
        self.phase("核对当前刻印", "、".join(self.state.acquired) or "没有识别出已持有刻印")
        self.click_text("返回$", [0, 0, 210, 90], .8)

    def select_signet(self):
        self.await_reward_until = 0.
        self.battle_finished = True
        self.active_hud_frames = 0
        self.phase("选择刻印")
        rows = choice_rows(self.items)
        if not rows:
            # 一张卡都没识别到：静默返回会让阶段循环原地空转、卡死在刻印页。
            if self.choice_empty >= 3:
                raise RunHalt("刻印选择页识别不到任何卡片，已停止并保存现场")
            self.choice_empty += 1
            # 标题会在卡片入场前先出现。看不到候选时不消耗重置次数。
            self.phase("等待刻印候选", f"等待卡片显示（{self.choice_empty}/3）")
            self.stop_event.wait(.5)
            return
        self.choice_empty = 0
        family_match = re.search(r"[「【\[]?(真我|黄金|鏖灭|空梦|螺旋|天慧|浮生|戒律|无限|旭光|繁星|刹那|救世)[」】\]]?的刻印", self.text)
        family = family_match.group(1) if family_match else ""
        ranked = rank_rows(rows, self.state, family)
        log_candidates(self.output, self.state, "选卡", ranked, family)
        if family and getattr(self, "families_path", None):
            self.families_path.write_text(json.dumps(self.state.signet_families, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
        signature = "|".join(normalize(r["text"]) for r in rows)
        if signature == self.choice_signature and time.monotonic()-self.choice_at < 2: return
        exclusive = family == "真我" or any("祝福" in r["text"] for r in rows)
        required = self.required_signet()
        if (exclusive and not self.checked_owned and not self.state.acquired
                and self.find("当前刻印", [480, 615, 340, 105])):
            self.owned_reads += 1
            if self.owned_reads >= 4:
                raise RunHalt("无法打开当前刻印列表，未重置候选")
            self.phase("打开当前刻印", "确认是否已持有流派专属")
            self.click_text("当前刻印", [480, 615, 340, 105], .8)
            return
        if exclusive and self.state.floor <= 1 and self.state.has(required) and self.exclusive_refresh < 6:
            optional = [name for name in key_exclusives(self.profile()) if not self.state.has(name)
                        and (not self.state.signet_priority or
                             any(signet_key(name) == signet_key(p) for p in self.state.signet_priority))]
            if (optional and not any(signet_key(optional[0]) == signet_key(r["text"]) for r in rows)
                    and self.click_text("重置刻印", [600, 630, 420, 90], .8)):
                self.exclusive_refresh += 1
                self.phase("刷新专属", f"寻找{optional[0]}，刷新 {self.exclusive_refresh}/6")
                return
        if exclusive and not self.state.has(required) and not any(compare_key(required) in compare_key(r["text"]) for r in rows):
            if self.state.floor <= 1 and not self.state.role_verified and not self.state.acquired:
                role = initial_exclusive_role(rows)
                if role and role != self.state.role:
                    raise RunHalt(f"初始专属与{role}相符，当前任务配置为{self.state.role}，已停止刷新，请核对出战角色")
            if self.exclusive_refresh >= 8: raise RunHalt(f"初始专属刷新 8 次仍未找到{required}")
            if self.click_text("重置刻印", [600, 630, 420, 90], .8):
                self.exclusive_refresh += 1
                self.phase("初始专属", f"寻找{required}，刷新 {self.exclusive_refresh}/8")
            else:
                self.choice_misses += 1
                if self.choice_misses >= 4:
                    raise RunHalt(f"缺少{required}且未能刷新刻印，已保留现场")
            return
        allowed_rows = [row for row in ranked if row["score"] > -1000]
        if not allowed_rows:
            if self.exclusive_refresh < 8 and self.click_text("重置刻印", [600, 630, 420, 90], .8):
                self.exclusive_refresh += 1
                self.phase("刷新禁用刻印", "当前仅有禁用刻印，尝试重置")
                return
            raise RunHalt("当前奖励只有禁用刻印可选，已停止并保留现场")
        chosen = allowed_rows[0]
        with (self.output / "decisions.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "floor": self.state.floor, "family": family, "candidates": ranked,
                "chosen": chosen["text"]}, ensure_ascii=False) + "\n")
        self.phase("选择刻印", f'{normalize(chosen["text"])[:64]}，{chosen["reason"]}')
        self.save(True)
        x, y = chosen["point"]
        # 纯键盘界面的图标区有时不响应。重试时换到同一张卡的标题行。
        if self.choice_misses:
            x = (740, 905, 660)[(self.choice_misses-1) % 3]
        pure = self.keyboard_layout()
        keyboard = pure and self.choice_misses % 2 == 0
        already_selected = pure and selected_signet(getattr(self, "frame", None), y)
        if not already_selected:
            if not (keyboard and self.select_with_hint(y)) and not self.click(x, y, delay=.45 if pure else .3):
                return
            self.read()
            if recover_frame(self, RunHalt):
                return
        # 面板已切换、弹出术语或候选已刷新时，不能点击下一页同一位置。
        if (not self.signet_page() or signet_detail_open(self.items)
                or not any(compare_key(chosen["text"]) == compare_key(row["text"])
                           for row in choice_rows(self.items))):
            self.choice_misses += 1
            if self.choice_misses >= 4:
                raise RunHalt("无法复核选中的刻印，已停止并保留现场")
            return
        if already_selected and keyboard:
            # Proton 有时漏掉同一帧的按下和松开。重试只按确认，不重选卡。
            self.phase("确认已选刻印", normalize(chosen["text"]))
            controller = self.context.tasker.controller
            if self.stopped(): return
            try:
                if not controller.post_key_down(73).wait().succeeded:
                    raise RunHalt("确认刻印时未能按下 I")
                self.stop_event.wait(.15)
            finally:
                if not controller.post_key_up(73).wait().succeeded:
                    raise RunHalt("确认刻印时未能松开 I")
            self.stop_event.wait(.8)
        elif keyboard and self.find("选择刻印", [1000, 620, 280, 100]):
            if not self.keyboard_confirm(): return
        elif not self.click(1147, 670, .6): return
        self.pending_signet = (chosen["text"], family, signature)
        self.choice_signature, self.choice_at = signature, time.monotonic()
        self.progress_at = time.monotonic()

    def story_page(self):
        return story_controls(self.items, self.text)

    def signet_heading(self):
        # 减负层和核心奖励的入场动画仍露出左上角层数，右下按钮最后才出现。
        return bool(self.find("的刻印$", [480, 70, 380, 55])
                    and self.find("选择英桀的刻印|解锁核心刻印", [480, 130, 560, 45])
                    and (self.find("^简略$", [1080, 90, 200, 90])
                         or self.find("^LShift", [500, 165, 160, 460])))

    def signet_page(self):
        if (stage_pause_page(self.text) or self.story_page() or self.in_shop()
                or ("请选择下一层" in self.text and "传送锚点" in self.text)
                or ("跳过剧情" in self.text and "确认" in self.text)
                or "点击空白处关闭界面" in self.text):
            return False
        # 未选卡时灰色按钮可能读不到，和关内接管一样接受标题与卡片组合。
        return ("选择刻印" in self.text or self.signet_heading() or
                (any(t in self.text for t in ("选择英桀的刻印", "真我的刻印"))
                 and bool(choice_rows(self.items))))

    def wait_signet_intro(self):
        if (not self.signet_heading() or self.find("选择刻印", [1000, 620, 280, 100])
                or not self.signet_page()):
            self.signet_preview, self.signet_waits = (), 0
            return False
        # 按钮持续漏读时，连续两帧候选相同也可选卡。入场帧不能确认上一次奖励。
        titles = tuple(row["text"] for row in choice_rows(self.items))
        if titles and titles == self.signet_preview:
            self.signet_waits = 0
            return False
        if self.signet_waits >= 3:
            raise RunHalt("刻印候选未稳定，已停止并保存现场")
        self.signet_preview = titles
        self.signet_waits += 1
        self.phase("等待刻印候选", f"等待卡片入场（{self.signet_waits}/3）")
        self.stop_event.wait(.5)
        return True

    def commit_signet(self):
        if not self.pending_signet: return
        text, family, signature = self.pending_signet
        # step 已取确认后的新帧。黑屏、缺字或单张卡漏识别不能作为获得刻印的证据。
        if self.signet_page():
            current = {signet_key(row["text"]) for row in choice_rows(self.items)}
            before = {signet_key(name) for name in signature.split("|")}
            # 双倍奖励可能保留未选项。已选卡消失且出现完整的新候选才能确认换页。
            fresh = [name for name in current - before if sum(c.isalpha() for c in name) >= 2]
            if not fresh or signet_key(text) in current or (current & before and len(current) < len(before)):
                if time.monotonic() - self.choice_at < 2:
                    return True
                self.pending_signet = None
                self.choice_misses += 1
                if self.choice_misses >= 4:
                    raise RunHalt("刻印确认多次未生效，已停止并保留现场")
                return False
        elif not self.text or not (read_floor(self.items) or self.arena() or "抵达层数-减负层" in self.text
                                   or "请选择下一层" in self.text or "战况报告" in self.text):
            return False
        self.state.record(text, family)
        if self.state.has(self.required_signet()): self.state.build_verified = True
        self.pending_signet = None
        self.choice_misses = 0
        self.reset_panel()
        self.phase("已获得刻印", normalize(text)[:48])
        # 减负层的两次奖励、选门面板之间会短暂露出关卡。重新截图后再决定是否寻路。
        if "抵达层数-减负层" in self.text and "请选择下一层" not in self.text:
            self.stop_event.wait(.6)
            return True

    def gate_panel(self):
        """传送锚点面板（减负/挑战奖励层）：按卡分桶读门名，集齐三张或等待超时后点优先级最高那张卡的中心。"""
        order = gate_order(self.state)
        if shop_due(self.state) and not self.state.signet_priority and "商店" in order and self.state.build_verified:
            order = ["商店"] + order
        if self.state.trial and self.state.floor >= TRIAL_LAST_FLOOR:
            self.finish_trial(False, "第 9 层只允许访问本层摊位，已停在传送锚点前，未进入第 10 层")
        # 试跑只使用本帧可见卡片，避免点到已经消失的商店标题。
        cards = {} if self.state.trial else self.panel_cards
        ambiguous = set()
        for item in self.items:
            x, y, w, h = item["box"]
            if not 155 <= y + h/2 <= 290: continue
            name = compare_key(item["text"])
            if name not in GATE_NAMES.values(): continue
            for index, (left, right) in enumerate(GATE_PANEL_BANDS):
                if left <= x + w/2 < right and abs(x + w/2 - GATE_PANEL_POINTS[index][0]) <= 130:
                    if self.state.trial and index in cards and cards[index] != name:
                        ambiguous.add(index)
                    cards[index] = name
        now = time.monotonic()
        if self.panel_since is None: self.panel_since = now
        if self.state.trial and (ambiguous or list(cards.values()).count("商店") > 1):
            if now - self.panel_since >= 7:
                self.finish_trial(False, "锚点标题冲突，无法确认商店位置，未点击")
            return True
        if len(cards) < 3 and now - self.panel_since < GATE_PANEL_WAIT_S:
            self.phase("选择下一层", f"等待三张卡识别（已认到 {len(cards)} 张）")
            return True
        usable = [i for i, name in cards.items() if name in order]
        if not usable:
            if self.state.trial and now - self.panel_since >= 7:
                self.finish_trial(False, "未确认可用锚点，保留选门界面")
            if now - self.panel_since >= 7:
                raise RunHalt("未能读到可用的传送锚点，已保存现场")
            self.phase("选择下一层", "等待可用锚点标题")
            return True
        if self.panel_attempts >= 5:
            raise RunHalt("传送锚点连续 5 次未切换，已停止并保留现场")
        self.panel_attempts += 1
        index = min(usable, key=lambda i: order.index(cards[i]))
        self.phase("选择下一层", f"点第 {index+1} 张卡：{cards[index]}")
        if self.state.trial:
            self.trial_leave(cards[index])
        self.click(*GATE_PANEL_POINTS[index], .8)
        self.panel_cards = {}
        self.panel_since = None
        return True

    def approach_merchant(self, detections):
        """13 是摊位，大于普通门标。看到购买交互后不再前进或尝试切层。"""
        shop = self.find(r"商店|菲[莉利]丝", [620, 150, 640, 360])
        if self.state.trial:
            if self.find("前往", [620, 150, 640, 360]):
                return False
            shop = self.find(TRIAL_STALL_TEXT, [620, 150, 640, 360])
        stalls = [r for r in detections if r.get("cls_index") == 13 and r.get("score", 0) >= .5]
        stall = max(stalls, key=lambda r: r["score"], default=None)
        orb = None
        if not stall and ((self.state.trial and self.trial_shop_floor == self.state.floor)
                          or (visit_stall(self.state) and self.state.floor in (9, 16))):
            orb = merchant_orb(getattr(self, "frame", None))
        tracked = self.merchant_steps > 0 and self.merchant_lost < 4
        if not stall and not orb and not tracked and not (shop and (self.state.trial or self.state.floor == 16 or self.resume_shop_attempts)):
            return False
        if self.merchant_attempts >= 3 or self.merchant_steps >= 18:
            if self.state.trial:
                self.finish_trial(False, "未能打开摊位，保留当前画面")
            self.phase("跳过摊位", "未能打开商店，继续寻找出口")
            self.shop_done = True
            self.shop_exit_steps = 2
            self.target = self.frame_target = self.last_gate = None
            self.state.target = ""
            return True
        self.target = self.frame_target = None
        self.state.target = ""
        if shop or (stall and self.hit("往世乐土-寻路-选择门-可进入猫猫商店")):
            if self.state.trial:
                # 一旦已与摊位交互，不因下一帧漏识别而继续走门。
                self.trial_shop_floor = self.trial_shop_floor or self.state.floor
            self.merchant_attempts += 1
            self.progress_at = time.monotonic()
            self.merchant_wait_until = self.progress_at + SHOP_OPEN_WAIT_S
            use_key = self.keyboard_layout() and self.merchant_attempts != 2
            self.phase("打开商店", f"第 {self.merchant_attempts} 次，{'按 R 交互' if use_key else '点击摊位'}")
            if use_key:
                if self.stopped(): return True
                if not self.context.tasker.controller.post_click_key(82).wait().succeeded:
                    raise RunHalt("商店交互按键失败")
                self.stop_event.wait(1)
            elif shop:
                x, y, w, h = shop["box"]
                self.click(x + w/2, y + h/2, 1)
            else:
                self.click(815, 300, 1)
            return True
        if self.nav_steps >= 40:
            raise RunHalt("接近摊位达到本层步数上限")
        self.merchant_steps += 1
        if orb:
            self.turns = self.merchant_lost = 0
            self.approach("商店摊位", orb[0], 2 * orb[1], True)
        elif stall:
            self.merchant_lost = 0
            if self.state.trial:
                self.turns = 0
                self.trial_shop_floor = self.state.floor
            x, _, w, _ = stall["box"]
            self.approach("商店摊位", x + w/2, w / 4, True)
        else:
            self.merchant_lost += 1
            if self.merchant_lost == 3:
                self.phase("复核商店位置", "横移让开人物遮挡，复核摊位")
                self.motion.walk(self.context, -76, .32, dy=0)
            else:
                self.phase("复核商店位置", "延续刚确认的摊位方向")
                self.motion.walk(self.context, 0, .62 if self.merchant_lost < 3 else .32)
            self.nav_steps += 1
        return True

    def prefer_another_gate(self, actual, detections):
        """门前只追有独立位置的高优先级目标，不能因模型把当前门认错而绕圈。"""
        order = gate_order(self.state)
        if (actual not in order or actual in ("商店", "首领") or self.final_clear
                or self.enter_attempts or self.gate_detours >= 4):
            return False
        better = set(order[:order.index(actual)])
        if not better:
            return False

        def distinct(gate):
            x, _, w, _ = gate["box"]
            return abs(x + w / 2 - 640) > max(90, w * .65)

        candidates = [g for g in detections if g.get("score", 0) >= .7
                      and GATE_NAMES.get(g.get("cls_index")) in better and distinct(g)]
        best = choose_gate(candidates, self.state)
        if best:
            self.gate_detours += 1
            self.gate_rechecks = 0
            self.target = best
            self.state.target = GATE_NAMES[best["cls_index"]]
            self.phase("门前改道", f"当前{actual}，优先靠近{self.state.target}")
            return True
        # 贴门时人物会挡住刚锁定的门标。停步复拍，再决定是否接受已核对的相邻门。
        if (self.target and self.state.target in better and self.gate_rechecks < 2
                and self.target.get("score", 0) >= .55):
            self.gate_rechecks += 1
            self.phase("复核优先门", f"{self.state.target} 暂时被挡，第 {self.gate_rechecks} 次")
            self.stop_event.wait(.2)
            return None
        return False

    def scan_gate_group(self, visible):
        """桌面端每层最多向门群远端扫一次，等门标展开后再按刻印顺序定向。"""
        if (self.gate_scan or self.target or self.final_clear or self.enter_attempts
                or not MoveInput.available(self.context) or not 1 <= len(visible) <= 2):
            return False
        order = gate_order(self.state)
        names = {GATE_NAMES[g["cls_index"]] for g in visible}
        if not order or order[0] in names or names.intersection({"商店", "首领"}):
            return False
        # 全部门标挤在同侧时才扫边，镜头居中、近门或同屏已有三门时直接选。
        centers = [g["box"][0] + g["box"][2] / 2 - 640 for g in visible]
        if min(centers) <= 185 and max(centers) >= -185:
            return False
        self.gate_scan = True
        delta = 84 if centers[0] > 0 else -84
        self.phase("观察相邻门", "门群位于视野边缘，调整视角后按优先级选择")
        self.swipe(760, 301, 760 + delta, 301, 200)
        return True

    def navigate(self):
        if not self.nav_started:self.nav_started=time.monotonic()
        previous_prompt, self.unnamed_prompt_frame = self.unnamed_prompt_frame, None
        # 贴门时模型可能漏检：优先读游戏提供的门名和交互提示。
        prompt, at_name = self.gate_prompt()
        detected_gates = None
        if self.state.trial:
            if not 1 <= self.state.floor <= TRIAL_LAST_FLOOR:
                raise RunHalt("试跑未确认安全楼层，禁止传送")
            if self.state.floor == TRIAL_LAST_FLOOR or self.trial_shop_floor == self.state.floor:
                self.trial_find_stall()
                return
            if self.state.floor >= 3:
                detected_gates = self.detect_gates()
                shop_gate = any(g.get("cls_index") == 10 and g.get("score", 0) >= .55
                                for g in detected_gates)
                if shop_gate:
                    self.shop_gate_seen_at = time.monotonic()
                elif (self.shop_gate_seen_at and time.monotonic() - self.shop_gate_seen_at < 14
                      and self.state.target == "商店" and at_name != "商店" and not prompt
                      and not any(g.get("cls_index") == 13 for g in detected_gates)):
                    # 高大角色对准商店后会挡住门标。短步跟进，避免下一帧转去相邻的普通门。
                    if self.nav_steps >= 40:
                        self.finish_trial(False, "接近商店门达到本层步数上限")
                    self.phase("复核商店门", "保持刚确认的方向")
                    self.motion.walk(self.context, 0, .38)
                    self.nav_steps += 1
                    return
                stall = any(g.get("cls_index") == 13 and g.get("score", 0) >= .5
                            for g in detected_gates)
                if shop_gate and at_name != "商店":
                    prompt, at_name = None, None
                elif not shop_gate and stall and prompt and at_name != "商店":
                    # 正站在普通门前，不能按 R。先走出交互范围再靠近摊位。
                    self.phase("避开传送门", "本层已看到商店摊位")
                    self.motion.walk(self.context, 0, .3, dy=76)
                    self.nav_steps += 1
                    if self.nav_steps >= 30:
                        self.finish_trial(False, "未能安全靠近商店摊位，未离开本层")
                    return
                elif not shop_gate and not prompt and self.approach_merchant(detected_gates):
                    return
            if at_name not in gate_order(self.state) or (
                    self.state.target == "商店" and at_name != "商店"):
                # 试跑时不接受无名的“前往”或仅由模型推测的目标。
                prompt, at_name = None, None
        # 门名由左侧面板确认、但「前往」小卡片 OCR 读不到时（不同场景对比度不同），
        # 连续几帧都读不到就按门前标准位置补点，避免站在门口干等。
        missing = bool(at_name) and at_name not in self.state.disabled_families and not prompt
        if not missing or at_name != self.last_prompt_name:
            self.prompt_missing = 0
        if missing and self.last_missing_frame is not self.items:
            self.prompt_missing += 1
        self.last_missing_frame = self.items if missing else None
        self.last_prompt_name = at_name
        blind = not self.state.trial and self.prompt_missing >= GATE_BLIND_READS
        if self.state.target in self.state.disabled_families:
            self.target = None
            self.state.target = ""
        if time.monotonic()-self.nav_started>180:
            if self.enter_attempts and (prompt or blind) and at_name and not self.gate_pause_used:
                self.start_gate_pause_recovery()
                return
            raise RunHalt("本层找门超过 180 秒，现场已保存")
        shopping = not self.state.trial and self.state.shop_enabled and not self.shop_done and not self.final_clear
        if self.state.shop_after and shopping and shop_due(self.state) and at_name != "商店" and (prompt or missing):
            detected_gates = self.detect_gates()
            if any(g.get("cls_index") == 10 and g.get("score", 0) >= .55 for g in detected_gates):
                prompt, at_name, blind = None, None, False
        elif self.state.shop_after and not self.state.trial and at_name == "商店" and not shop_due(self.state):
            detected_gates = self.detect_gates()
            if any(GATE_NAMES.get(g.get("cls_index")) in gate_order(self.state)
                   and g["cls_index"] not in (10, 13) and g.get("score", 0) >= .55 for g in detected_gates):
                prompt, at_name, blind = None, None, False
        if shopping and visit_stall(self.state) and not prompt and not at_name:
            detected_gates = self.detect_gates()
            if self.approach_merchant(detected_gates):
                return
        if at_name in self.state.disabled_families:
            if self.nav_steps >= 40:
                raise RunHalt("未能离开禁用门，已保存现场")
            self.phase("避开禁用门", at_name)
            self.target = self.frame_target = self.last_gate = None
            self.state.target = ""
            self.motion.walk(self.context, 0, .45, dy=76)
            self.nav_steps += 1
            return
        # 左侧锚点说明比右侧「前往」更早出现。站定复拍，避免擦过门导致重新找一圈。
        # 保留原来的三帧同名要求，禁止试跑、禁用门或改道时补按。
        if (at_name and missing and not self.state.trial and not blind
                and ("启动传送锚点" in self.text or "下一层" in self.text)):
            self.phase("复核门前提示", f"已读到{at_name}，停步等前往按钮")
            self.stop_event.wait(.2)
            return
        if at_name and (prompt or blind) and not self.final_clear:
            if detected_gates is None:
                detected_gates = self.detect_gates()
            divert = self.prefer_another_gate(at_name, detected_gates)
            if divert is None:
                return
            if divert:
                prompt, at_name, blind = None, None, False
        left = "".join(normalize(i["text"]) for i in self.items if i["box"][0] < 370 and 210 < i["box"][1] < 480)
        # 门前优先级复核通过后再交互。试跑始终要求能读到合法门名。
        prompt_only = bool(prompt) and not at_name and not self.state.disabled_families
        if (prompt or blind) and at_name not in self.state.disabled_families and (
                at_name or prompt_only
                or (self.final_clear and re.search('下一层.*(作战|挑战)', left))
                or (self.state.target == "首领" and re.search("首领|挑战|最后", left))):
            actual = at_name or self.state.target
            # 擦过门时会残留半透明的「前往」。无门名也无跟踪目标时等下一次 read() 的独立 OCR。
            if not actual and (previous_prompt is None or previous_prompt is self.items):
                self.unnamed_prompt_frame = self.items
                self.phase("复核前往提示", "未读到门名，等待下一帧")
                return
            if self.state.target and actual != self.state.target:
                self.phase("门前复核", f"模型预判 {self.state.target}，游戏文字确认 {actual}，采用已确认门")
            limit = GATE_AFTER_PAUSE_ATTEMPTS if self.gate_pause_used else GATE_CLICK_MAX_ATTEMPTS
            if self.enter_attempts >= limit:
                if not self.gate_pause_used:
                    self.start_gate_pause_recovery()
                    return
                raise RunHalt("暂停并继续后又尝试前往 3 次仍未切层，现场已保存")
            self.enter_attempts += 1
            # “前往”文字在长条交互框左侧；优先点框内中部，失败后
            # 再用当前帧的文字位置和另一处框内位置，不能复用旧坐标。
            desktop = DesktopInput.available(self.context)
            offsets = GATE_CLICK_OFFSETS_PC if desktop else GATE_CLICK_OFFSETS
            offset = offsets[(self.enter_attempts - 1) % len(offsets)]
            if prompt:
                x, y, w, h = prompt["box"]
                point = (min(1279 if desktop else 1040, x + w / 2 + offset), y + h / 2)
                note = ""
            else:
                blind = GATE_BLIND_PROMPT_PC if desktop else GATE_BLIND_PROMPT
                point = (min(1040, blind[0] + offset), blind[1])
                note = "（未读到前往提示，按门前位置补点）"
            # 纯键盘布局按 R 进入，键鼠布局先点按钮。同层仍有提示时交替重试。
            use_key = desktop and (not prompt or self.enter_attempts % 2 == int(self.keyboard_layout()))
            action = "按 R 交互" if use_key else f"点击 {int(point[0])},{int(point[1])}{note}"
            self.phase("点击前往", f"{actual or '门名未确认'}，第 {self.enter_attempts} 次，{action}")
            self.save(True)
            self.enter_pending = self.state.floor
            if self.state.trial:
                self.trial_leave(actual)
            self.state.target = actual
            self.enter_at = time.monotonic()
            self.enter_failure_reads = 0
            if self.final_clear:self.final_gate_clicked=True
            if use_key:
                if self.stopped(): return
                if not self.context.tasker.controller.post_click_key(82).wait().succeeded:
                    raise RunHalt("传送门交互按键失败")
                self.stop_event.wait(.8)
            else:
                self.click(*point, 1.2)
            self.progress_at = time.monotonic()
            return
        if self.nav_steps >= 40: raise RunHalt("靠近门 40 步仍未读到交互提示，现场已保存")
        if detected_gates is None:
            detected_gates = self.detect_gates()
        gates = [gate for gate in detected_gates
                 if GATE_NAMES.get(gate.get('cls_index')) not in self.state.disabled_families]
        # 10 是通往商店层的门，13 是摊位。跳过购买不应屏蔽唯一的商店层入口。
        skip_shop = not (shopping and visit_stall(self.state)) and not (self.state.trial and self.state.floor >= 3)
        gates = [r for r in gates if r.get("cls_index") != 13]
        if self.state.trial:
            allowed = gate_order(self.state)
            gates = [r for r in gates if GATE_NAMES.get(r.get("cls_index")) in allowed
                     or r.get("cls_index") not in GATE_NAMES]
        if shopping and shop_due(self.state) and (self.state.shop_after or not self.state.signet_priority) and self.state.floor < 16 and any(
                g.get("cls_index") == 10 and g.get("score", 0) >= .55 for g in gates):
            gates = [g for g in gates if g.get("cls_index") == 10]
            if self.state.target != "商店":
                self.target = self.last_gate = None
                self.state.target = ""
        if self.state.floor == 16 and any(g.get("cls_index") == 23 and g.get("score",0) >= .55 for g in gates):
            gates = [g for g in gates if g.get("cls_index") == 23]
        visible = [r for r in gates if r.get("cls_index") in GATE_NAMES and r.get("score",0)>=.55]
        if not prompt and not at_name and self.scan_gate_group(visible):
            return
        if self.target and visible and not self.final_clear:
            order = gate_order(self.state)
            best = choose_gate(visible, self.state)
            if best and (self.state.target not in order or
                         order.index(GATE_NAMES[best["cls_index"]]) < order.index(self.state.target)):
                self.target = self.last_gate = None
                self.state.target = ""
        gate = None
        if self.target:
            selected = [r for r in visible if GATE_NAMES[r["cls_index"]] == self.state.target]
            # 转正后人物会挡住门标，放宽的阈值只用于追踪已确认目标，不能选新门。
            if not selected:
                selected = [r for r in gates if r.get("cls_index") == self.target["cls_index"]
                            and r.get("score", 0) >= .35 and abs(r["box"][0]+r["box"][2]/2-640) <= 110]
            gate = min(selected, key=lambda r:abs(r["box"][0]+r["box"][2]/2-self.target["box"][0]-self.target["box"][2]/2)) if selected else None
            occluded = (self.target["box"][2] < 90 and any(
                r.get("cls_index") == 0 and r["box"][0] <= 640 <= r["box"][0] + r["box"][2]
                for r in gates))
            if (not gate and visible and not self.lost_frames and self.target["box"][2] < 100
                    and self.target.get("score", 0) >= .55
                    and self.state.target in gate_order(self.state)):
                self.lost_frames = 1
                self.phase("复核优先门", f"保留{self.state.target}，等遮挡消失")
                self.stop_event.wait(.2)
                return
            if not gate and self.lost_frames >= (2 if occluded else 1):
                self.target = self.frame_target = self.last_gate = None
                self.state.target = ""
        if not self.target:
            gate = min(visible,key=lambda g:abs(g['box'][0]+g['box'][2]/2-640)) if self.final_clear and visible else choose_gate(gates, self.state)
        if gate:
            self.lost_frames = self.opening_reads = 0
            self.target = gate
            self.state.target = GATE_NAMES[gate["cls_index"]]
            box = gate["box"]; cx=box[0]+box[2]/2
            self.frame_target = None
            self.approach(self.state.target, cx, box[2], True)
        else:
            self.lost_frames += 1
            if self.target and self.target["box"][2] >= 100 and self.lost_frames == 1:
                # 刚转镜头后门标可能被角色或召唤物挡住；只有上一步确实前进过才后退。
                if self.turned_to_gate:
                    self.turned_to_gate = False
                    self.phase("复核近门位置", "转向后门标被遮挡，短步接近后复核")
                    self.motion.walk(self.context, 0, .25)
                    self.nav_steps += 1
                    return
                # 已贴近的门突然消失，可能越过交互范围；禁止继续前冲。
                self.phase("复核近门位置", "近门目标消失，短步后退后重新观察")
                self.motion.walk(self.context, 0, .25, dy=76)
                return
            opening = any(r.get("cls_index") == 9 and r.get("score", 0) >= .45 for r in gates)
            self.opening_reads = self.opening_reads + 1 if opening else 0
            if not visible and 0 < self.opening_reads <= 2:
                self.shop_passing = False
                self.phase("等待传送门展开")
                return
            # 逝火的终墓中延伸到屏幕顶部的岩壁裂纹常被判为侧门。
            frames = [r for r in gates if r.get("cls_index") in (8, 9, 24) and r.get("score", 0) >= .3
                      and not (r["cls_index"] == 24 and r["box"][1] < 45 and r["box"][3] > 300)]
            blocked_visible = any(GATE_NAMES.get(g.get('cls_index')) in self.state.disabled_families
                                  and g.get('score', 0) >= .55 for g in detected_gates)
            # 商店遮挡：门就在商店后面，纯转视角永远看不到门框。
            # 安卓端用 pipeline 的「看到商店→前进」「在商店旁→直走」两个兜底。
            # 这里只在「首次看到商店」时判定一次并置位 shop_passing，之后连续走完
            # 固定步数；不再逐帧重检商店——实测模型对移动中的商店检出率不稳，
            # 逐帧判定会让 8 步被「转动视角找门」反复打断（85 秒才走完）。
            if skip_shop and not visible and not frames and self.shop_steps < SHOP_PASS_STEPS:
                if self.shop_steps == 0:
                    shops = [r for r in detected_gates
                             if r.get("cls_index") == 13 and r.get("score", 0) >= .3]
                    self.shop_passing = bool(shops)
                if self.shop_passing:
                    self.shop_steps += 1
                    self.phase("绕开商店", f"商店挡住门框，向前通过（{self.shop_steps}/{SHOP_PASS_STEPS}）")
                    self.motion.walk(self.context, 0, .5, dy=-76)
                    self.nav_steps += 1
                    return
            elif self.shop_passing:
                # 走完步数，或已经检出门 / 读到了「前往」，本轮绕行结束；
                # 下一帧若门又消失也不再续走，避免在门口来回踱步。
                self.shop_passing = False
            # 16 层是「商店+首领」双层：场景整片紫红岩壁与粉色裂纹，
            # 颜色兜底会把背景光柱当成门框（实测 20:52:13 命中 [504,196,111,207]，
            # 框内是背景光柱），把角色带偏后触发 180 秒找门超时。
            # 该层改为只认模型检测，不启用颜色兜底。
            if not frames and not visible and not blocked_visible and self.state.floor != 16:
                frames=red_portals(self.frame) or dormant_anchors(self.frame)
            if frames and not visible:
                self.frame_target=frames;self.frame_lost=0
                # 多扇门分散时选屏幕中心最近的一扇，避免向两扇门的空隙走。
                box = min((r["box"] for r in frames), key=lambda b: abs(b[0]+b[2]/2-640))
                self.approach("待展开", box[0]+box[2]/2, box[2], False)
            else:
                if self.target and self.target["box"][2] < 100 and self.lost_frames <= 2:
                    self.phase("保持接近方向", "转向后目标被角色遮挡，先向前短走")
                    self.motion.walk(self.context,0,.5)
                    self.stop_event.wait(.25)
                    self.nav_steps+=1
                    return
                if not (visible or blocked_visible or prompt or at_name) and self.follow_lost_frame(gates):
                    return
                if not (visible or blocked_visible or prompt or at_name) and self.peek_past_character(gates):
                    return
                self.frame_target=None
                if self.turns and self.turns % 8 == 0:
                    if self.nav_recoveries >= 4: raise RunHalt("贴门恢复 4 次仍未读到门名，现场已保存")
                    # 小门框被岩柱遮住时，旧目标也必须释放；单纯转动视角无法脱离碰撞。
                    self.phase("恢复走门", "清除丢失目标，后退横移离开遮挡后重新识别")
                    self.motion.walk(self.context, 0, .7, dy=76)
                    self.motion.walk(self.context, -76 if self.nav_recoveries % 2 == 0 else 76, .8, dy=0)
                    self.nav_recoveries += 1
                    self.forget_gate()
                    self.turns += 1
                    return
                # 切换阶段时 phase 已留图，连续转动只每四次补一张。
                if self.state.phase == "转动视角找门" and (self.turns+1) % 4 == 0:
                    self.save(True)
                self.phase("转动视角找门", f"第 {self.turns+1} 次")
                # 桌面端视角拖动换算比模拟器小，单次多转一点、允许多转几轮，
                # 否则容易在门刚好卡在视野边缘时一直找不到。
                self.swipe(900, 301, 700, 301, 320)
                self.turns += 1
                if self.turns >= 40:
                    raise RunHalt("40 次视角搜索及位置恢复后仍未找到可确认的门，现场已保存")

    def gate_prompt(self):
        # PC 的「前往」在右侧更靠下（实测 x≈1105..1250、y≈428..467），
        # 模拟器在 x 650..1050、y 190..410；两者都覆盖，避免 PC 永远读不到提示。
        prompt = self.find("前往", [620, 150, 640, 360])
        left = "".join(normalize(i["text"]) for i in self.items
                       if i["box"][0] < 370 and 210 < i["box"][1] < 480)
        # 禁用的门也要识别出身份，才能拒绝其交互，不能把它当未知门。
        family = next((name for name in dict.fromkeys(GATE_NAMES.values()) if name in left), None)
        if not family and re.search("菲[莉利]丝", left):
            family = "商店"
        if self.state.trial:
            names = {name for name in GATE_NAMES.values() if name in left}
            if len(names) > 1 or (family == "商店" and not re.search(
                    r"(?:菲[莉利]丝的?商店|猫猫商店|^商店$|下一层(?:为|是)?商店)", compare_key(left))):
                family = None
        if not family and re.search("下一层.*(作战|挑战)", left) and self.state.target == "首领":
            family = "首领"
        return prompt, family

    def wait_gate_entry(self):
        """门前持续不变才重试；加载或楼层 OCR 暂缺时禁止移动。"""
        if self.enter_pending is None:
            return False
        elapsed = time.monotonic() - self.enter_at
        if elapsed < GATE_CLICK_CHECK_S:
            return True
        observed = read_floor(self.items)
        prompt, family = self.gate_prompt()
        same_floor = (observed and observed[0] == self.enter_pending) or (
            not observed and "抵达层数-减负层" in self.text and self.enter_pending in (0, 7, 8))
        same_gate = (same_floor
                     and (family == self.state.target or (not family and prompt and not self.state.disabled_families))
                     and (prompt or self.prompt_missing >= GATE_BLIND_READS))
        self.enter_failure_reads = self.enter_failure_reads + 1 if same_gate else 0
        if self.enter_failure_reads >= 2:
            if self.state.trial:
                if family != self.state.target or not prompt:
                    if elapsed >= GATE_LOAD_WAIT_S:
                        self.finish_trial(False, "传送门交互后未复核到原门名称，停止重试")
                    return True
                self.trial_departure = self.trial_shop_floor = None
            self.enter_pending = None
            self.enter_failure_reads = 0
            self.phase("进门未生效", "同层门名和前往仍在，重新识别交互位置")
            if self.enter_attempts and self.enter_attempts % len(GATE_CLICK_OFFSETS) == 0:
                self.phase("调整门前位置", "连续点击未切层，短步后退后重新靠近")
                self.motion.walk(self.context, 0, .25, dy=76)
            # 调整后必须重新截图，不能在同一帧立即点击。
            return True
        # 点击后一直没切层、也没稳定读到门前信息：多半是擦过传送门（OCR 短暂看到「前往」），
        # 先反向走一小步并转视角，再重新靠近最近的门；次数有上限，用尽后回到原有超时逻辑。
        if (observed and observed[0] == self.enter_pending and not prompt and not family
                and not same_gate and elapsed >= GATE_ENTER_RETRY_S
                and self.enter_recovery < GATE_ENTER_RECOVERIES):
            if self.state.trial:
                # 有效交互区很窄，走过头时原门文字会完全消失。只在同层战后 HUD
                # 确认后重新定位，仍由 navigate 重新核对门名，不能直接重发 R。
                if not self.hit("乐土自动-刷新门") or self.state.floor >= TRIAL_LAST_FLOOR:
                    if elapsed >= GATE_LOAD_WAIT_S:
                        self.finish_trial(False, "未能确认战后原楼层，停止传送")
                    return True
                self.trial_departure = self.trial_shop_floor = None
            self.enter_recovery += 1
            self.enter_pending = None
            self.enter_failure_reads = 0
            self.forget_gate()
            self.phase("门前重试", f"点击前往未生效，后退并转视角重新靠近（第 {self.enter_recovery}/{GATE_ENTER_RECOVERIES} 次）")
            self.motion.walk(self.context, 0, .30, dy=96)
            self.swipe(760, 301, 640, 301, 260)
            return True
        if elapsed < GATE_LOAD_WAIT_S:
            return True
        # 加载末尾刚出现新层时，给 update_floor 留一次独立截图复核的机会。
        if (elapsed < GATE_LOAD_WAIT_S + 5 and observed and observed == getattr(self, "floor_candidate", None)
                and observed[0] == self.enter_pending + 1):
            return True
        if self.state.trial:
            self.finish_trial(False, "进门后未核对到新楼层或原门，停止重复交互")
        if same_floor:
            self.enter_pending = None
            self.enter_failure_reads = 0
            self.forget_gate()
            self.phase("重新确认门前位置", "等待切层超时，重新识别门和交互提示")
            return True
        raise RunHalt("进门后 30 秒仍无法确认楼层，已停止并保存现场")

    def start_gate_pause_recovery(self):
        """同层只恢复一次，不在加载画面里尝试打开暂停。"""
        if self.stopped():
            return
        self.gate_pause_used = True
        self.gate_recovery_phase = "pause"
        self.gate_recovery_at = time.monotonic()
        self.enter_pending = None
        self.enter_failure_reads = 0
        self.phase("暂停恢复门前交互", "多次前往无效，暂停后继续战斗再尝试")
        self.click(43, 36, .5)

    def recover_gate_pause(self):
        if self.gate_recovery_phase is None:
            return False
        if self.stopped():
            return True
        paused = stage_pause_page(self.text)
        elapsed = time.monotonic() - self.gate_recovery_at
        if self.gate_recovery_phase == "pause":
            if paused and self.click_text("^继续战斗$", [800, 570, 480, 150], .6):
                self.gate_recovery_phase = "resume"
                self.gate_recovery_at = time.monotonic()
                self.phase("继续战斗恢复交互", "等待返回关卡，重新识别前往")
                return True
            if elapsed >= GATE_PAUSE_WAIT_S:
                raise RunHalt("门前恢复未能打开暂停或识别继续战斗，现场已保存")
            return True
        if not paused and (self.arena() or "抵达层数-减负层" in self.text or
                           ("抵达层数" in self.text and read_floor(self.items))):
            self.gate_recovery_phase = None
            self.enter_attempts = self.enter_failure_reads = 0
            self.forget_gate()
            self.nav_started = self.progress_at = time.monotonic()
            self.phase("暂停恢复完成", "重新识别门，最多再尝试前往 3 次")
            # 返回关卡这一帧只确认恢复，下次截图才允许点击。
            return True
        if elapsed >= GATE_PAUSE_WAIT_S:
            raise RunHalt("门前恢复点击继续战斗后未返回关卡，现场已保存")
        return True

    def remember_battle_status(self):
        """按当前 HUD 的有效读数更新战败回顾。缺失的条形不推断为零。"""
        hp = self.find(r"^\d{1,5}/\d{1,5}$", [296, 620, 165, 42])
        sp, capacity = read_keyboard_energy(self.items)
        if hp:
            current, maximum = map(int, normalize(hp["text"]).split("/"))
            if 0 <= current <= maximum and maximum > 0:
                self.retry.last_status.update(hp=round(current / maximum, 4), at=time.time())
        if capacity:
            self.retry.last_status.update(sp=round(sp / capacity, 4), at=time.time())
        return sp, capacity

    def record_defeat(self):
        self.retry.defeats += 1
        self.phase("本层战斗失败", f"同层第 {self.retry.defeats} 次")
        row = dict(at=time.time(), floor=self.state.floor, role=self.state.role,
                   variant=self.state.variant, attempt=self.retry.defeats,
                   last_status=self.retry.last_status, recent_actions=list(self.combat.recent_actions),
                   frame=getattr(self, "last_frame", None))
        with (self.output / "defeats.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
        if self.wolf_immunity_reads >= 3:
            raise RunHalt("奔狼的领主战斗失败，多帧出现免疫。下次开局请检查首领预览与冰冻输出是否相配")
        if self.retry.defeats >= MAX_FLOOR_DEFEATS:
            raise RunHalt(f"同层连续战败 {self.retry.defeats} 次，未计作通关")

    def retry_defeat(self, banner=False):
        """一次战败从提示页到重新入场只计一次。旧成绩、黑屏和过场期间禁止出招。"""
        retry = self.retry
        if (self.state.trial or self.settlement_requested or self.final_clear
                or self.state.floor >= 18 or "是否放弃" in self.text):
            raise RunHalt("当前画面不允许重试本层，保留现场")
        now = time.monotonic()
        if retry.started is None:
            retry.started = now
            self.record_defeat()
        resume = retry_continue_button(self.items, self.text)
        if retry.requested:
            if now - retry.started > 60:
                raise RunHalt("重试后未确认原层战斗画面，已保留本局进度")
            if resume and not retry.continued:
                # 只续接一次，沿用原重打时限；仍需两帧核对原层才允许出招。
                retry.hud = self.floor_candidate = None
                self.phase("续接失败楼层", "重试后出现挑战进度，继续原局")
                x, y, w, h = resume["box"]
                retry.continued = self.click(x+w/2, y+h/2, 1.5, hold=.14)
                return
            observed = read_floor(self.items)
            if (not observed or observed[1] not in (17, 18) or observed[0] > 17
                    or (self.state.floor and observed[0] != self.state.floor)
                    or any(s in self.text for s in ("重新挑战本层", "直接结算", "当前挑战进度",
                                                     "挑战得分", "战况报告", "继续挑战"))
                    or not self.arena()):
                retry.hud = None
                self.floor_candidate = None
                return
            # 从失败成绩页接管时尚无楼层，沿用正常的两帧核对和角色验证。
            if not self.state.floor:
                self.update_floor()
            if retry.hud != observed or not self.state.floor:
                retry.hud = observed
                return
            self.phase("重试入场", f"已核对原层，开始第 {retry.defeats + 1} 次战斗")
            self.combat = self.new_combat()
            self.retry = FloorRetry(defeats=retry.defeats)
            self.enter_pending = self.floor_candidate = self.pending_signet = None
            self.combat_capture_at = 0
            self.reset_attempt()
            return
        if now - retry.started > 15:
            raise RunHalt("战败后未核对到安全的重试入口，已保留本局进度")
        button = resume or retry_button(self.items, self.text)
        if button:
            self.phase("重试失败楼层", f"第 {retry.defeats} 次重试，保留已有刻印")
            x, y, w, h = button["box"]
            if self.click(x+w/2, y+h/2, 1.5, hold=.14):
                self.floor_candidate = None
                retry.requested = True
                retry.continued = bool(resume)
                retry.started = time.monotonic()
            return
        # 两个按钮可能比「挑战得分」先出现。只在纯提示页点空白，绝不盲按 K/I。
        self.phase("等待重试入口", "核对挑战得分和独立的重新挑战本层按钮")
        if (banner and not retry.tip_closed and not any(
                word in self.text for word in ("结算", "重新挑战", "挑战得分", "当前挑战进度", "继续挑战"))):
            retry.tip_closed = self.click(640, 650, 1)

    def frontend(self):
        text = self.text
        if not self.state.trial and '签到奖励' in text and '每日签到' in text:
            self.phase('关闭登录签到', '领取已出现的签到奖励')
            return self.click_text('^领取$', [600,610,350,110], .8)
        if "跳过剧情" in text and "确认" in text:
            self.phase("跳过对话")
            if self.find("^确认$", [650,420,380,160]) and self.keyboard_layout():
                return self.keyboard_confirm()
            return self.click_text("^确认$", [650,420,380,160])
        # 关内 HUD（有血量/层数/得分）不可能是对话：即使模板误命中也不点跳过，
        # 否则会在跑图或领奖画面里反复敲空格，把画面顶住不动。
        if self.story_page():
            # 全屏 OCR 有时把「自动」和「跳过」合成同一行，不能点合并框中心。
            if self.story_attempts >= 4:
                raise RunHalt("剧情跳过未生效，保留现场")
            self.story_attempts += 1
            self.phase("跳过对话")
            return self.click(1200, 40)
        if self.state.trial:
            return False
        if "锈蚀之徽" in text and "上限" in text:
            self.phase("关闭奖励提示")
            return self.click_text("确定|确认", [300,280,700,300])
        if self.settlement_requested:
            # 退出请求之后不能再点继续挑战、重试本层或开启新局。
            return False
        if "重新挑战本层" in text and "直接结算" in text:
            if not self.find("^重新挑战本层$") or not self.find("^直接结算$"):
                raise RunHalt("未单独识别重新挑战本层按钮，已保留现场")
            self.retry_defeat()
            return True
        # 有继续入口时保留本局进度，从当前楼层接续。
        if "直接结算" in text and "继续挑战" in text:
            # 失败停在首领层时，继续挑战才能保留本局刻印并重试；
            # 直接结算会回大厅，但再次打开深层序列仍会回到这张进度页。
            self.phase("恢复残留挑战", "继续上一轮首领层")
            if self.click_text("^继续挑战$", [630, 420, 650, 300], 1):
                return True
            raise RunHalt("未单独识别继续挑战按钮，已保留本局进度")
        if "当前挑战进度" in text:
            raise RunHalt("未确认继续挑战入口，已保留本局进度")
        if "出战位" in text and "支援位" in text and "开始战斗" in text:
            self.phase("出战准备", "沿用当前角色、助战和追忆之证")
            self.state = RunState(**{key: getattr(self.state, key) for key in (
                "role", "variant", "exclusive_priority", "buff_priority", "gate_priority",
                "disabled_families", "shop_enabled", "signet_priority", "signet_families", "trial", "shop_after",
                "keyboard_ultimate")})
            self.motion.state = self.state
            self.fresh_run = True
            self.verified_difficulty = self.start_difficulty = ""
            self.boss_entry_score = self.extra_room_score = None
            self.reduced_run = self.reduced_hud = False
            self.final_clear=self.final_exit=self.final_gate_clicked=self.settlement_requested=False
            self.settlement_result_seen=False
            self.checkpoint.unlink(missing_ok=True)
            self.progress_at = time.monotonic()
            return self.click_text("^开始战斗$", [930,590,350,130],1)
        if "首领预览" in text and "开始战斗" in text:
            self.phase("深层序列", "沿用游戏当前难度")
            return self.click_text("^开始战斗$", [990,480,290,150],1)
        if "命定的歧路" in text and "深层序列" in text:
            self.phase("进入深层序列")
            return self.click_text("深层序列", [1000,0,280,180],1)
        if "往世乐土" in text and ("记忆战场" in text or "万象虚境" in text):
            self.phase("进入往世乐土")
            return self.click_text("^往世乐土$", None,1)
        if self.find("^挑战$",[500,20,400,140]) and "出击" in text:
            self.phase("打开挑战入口")
            return self.click_text("^挑战$",[500,20,400,140],.8)
        if "女武神" in text and "补给" in text and "出击" in text:
            self.phase("从舰桥出发")
            return self.click_text("^出击$",[1050,230,230,260],1)
        return False

    def in_shop(self):
        return bool("升级刻印" in self.text and self.find("购买刻印", [0, 50, 330, 170]))

    def leave_shop(self, reason):
        if self.shop_returns >= 4:
            raise RunHalt("商店返回 4 次后仍在店内，已保留现场")
        self.shop_returns += 1
        if self.state.floor and self.state.floor not in self.state.shop_visits:
            self.state.shop_visits.append(self.state.floor)
        self.shop_done = True
        self.merchant_wait_until = 0.
        self.forget_gate()
        if self.shop_returns == 1:
            self.shop_exit_steps = 2
            self.shop_steps = 0
            self.turns = self.nav_steps = self.nav_started = 0
        self.phase("离开商店", reason)
        if not self.click_text("返回$", [0, 0, 235, 95], .8, hold=.22 if self.shop_returns > 1 else 0):
            if not self.context.tasker.controller.post_click_key(
                    27 if DesktopInput.available(self.context) else 4).wait().succeeded:
                raise RunHalt("未能退出商店")
            self.stop_event.wait(.8)

    def confirmed_shop_sale(self, title):
        frame = getattr(self, "frame", None)
        if sold_in_shop(self.items, title):
            # 只从本店已确认的成交画面取完整文字。换店时随库存清空。
            labels = [i["box"][1] for i in self.items if normalize(i["text"]) == "已售罄"
                      and 365 <= i["box"][0] < 390 and 80 <= i["box"][1] <= 585]
            if labels:
                self.inventory.sale_glyphs = shop_sale_glyphs(frame, max(labels) + 2, shifts=4)
            return True
        sample = self.inventory.sale_glyphs
        if sample is None or not self.in_shop():
            return False
        # 已滑到底时，仅有三个字的顶部露出。三个字须在同一偏移下各自匹配。
        visible = shop_sale_glyphs(frame, 615)
        return (visible is not None and np.any(((sample * visible).sum(axis=(1, 3)) > .90).all(axis=1))
                and sold_in_shop(self.items, title, clipped=True))

    def shop(self):
        if not self.state.shop_enabled or getattr(self, "shop_done", False):
            return self.leave_shop("按设置跳过或已完成购买")
        self.phase("商店补强", f"按{self.state.role}当前流派选择刻印")
        self.progress_at=time.monotonic()
        coins = read_shop_coins(self.items)
        # 币数读不到不代表花光了。等待扣款确认期间不要向同一商品重复发起购买。
        if coins is None:
            self.shop_read_misses += 1
            if self.shop_read_misses >= 5:
                raise RunHalt("连续 5 次未读到商店银币，已停止购买并保留现场")
            return
        self.shop_read_misses = 0
        # 再次截图后仍按原订单核账，避免把迟到的扣款当作另一笔购买的起始余额。
        retry = self.inventory.retry_order
        if retry:
            self.shop_pending, self.inventory.retry_order = retry, None
        if self.shop_pending:
            title, before, price, sent_at = self.shop_pending
            if coins == before and time.monotonic() - sent_at < 2:
                return
            if before - coins == price and self.confirmed_shop_sale(title):
                self.state.record(title)
                self.phase("商店购买成功", f"{title}，扣除 {price} 银币，余额 {before} → {coins}")
            elif before - coins == price:
                # 列表最下方的「已售罄」可能被固定操作栏截断。只移动列表，绝不补点购买。
                if (not self.shop_revealed_sale and self.in_shop() and any(
                        350 <= i["box"][0] < 1100 and 480 <= i["box"][1] < 630
                        and signet_key(i["text"]) == signet_key(title) for i in self.items)):
                    self.shop_revealed_sale = True
                    self.phase("核对售罄标记", f"上滑核对底行 {title}")
                    self.swipe(965, 500, 965, 355, 350)
                    return
                if time.monotonic() - sent_at < 3:
                    self.phase("核对售罄标记", title)
                    return
                self.phase("未确认购买", f"已扣 {price} 银币，未确认 {title} 售罄，不计入持有")
                self.save(True)
            elif (retry and before == coins and self.in_shop()
                  and (button := self.find("^购买刻印$", [970, 610, 310, 110]))
                  and any(compare_key(r["title"]) == compare_key(title) and r["price"] == price
                          and shop_row_selected(self.frame, r["y"]) for r in shop_rows(self.items))):
                # 第二次仍须在售、选中且同价。只在当前按钮文字内换点，延长桌面按压。
                x, y, w, h = button["box"]
                if self.click(x + w / 4, y + h / 2, .8, hold=.32):
                    self.shop_pending = (title, before, price, time.monotonic())
                return
            elif (before == coins and signet_key(title) not in self.shop_retries and self.in_shop()
                  and any(signet_key(r["title"]) == signet_key(title) and r["price"] == price
                          for r in shop_rows(self.items))):
                # 余额和在售标价连续两次相同后，下一帧才允许复核并重试一次。
                self.shop_unchanged += 1
                if self.shop_unchanged < 2:
                    self.phase("等待商店扣款", title)
                    return
                self.shop_retries.add(signet_key(title))
                self.inventory.retry_order, self.shop_pending = self.shop_pending, None
                self.phase("重新定位商品", f"{title} 仍在售且银币未变，重新确认一次")
                return
            else:
                self.phase("未确认购买", f"{title}，跳过此项以免重复扣款")
            self.shop_seen.add(signet_key(title))
            self.shop_pending=None
            return
        current = shop_rows(self.items)
        inv = self.inventory
        if not inv.scanned:
            inv.observe(current)
            log_candidates(self.output, self.state, "商店", rank_rows(current, self.state), coins=coins)
            if not inv.scanned:
                self.phase("扫描商店", f"已识别 {len(inv.goods)} 件，向下翻页 {inv.scrolls}")
                self.save(True)
                self.swipe(965, 545, 965, 230, 350)
                return
            self.phase("商店排序", f"本次共识别 {len(inv.goods)} 件，余额 {coins} 银币")
        ranked = rank_rows(inv.goods.values(), self.state)
        candidates = [r for r in ranked if 0 < r["price"] <= coins and r["score"] >= 180
                      and signet_key(r["title"]) not in self.shop_seen]
        if candidates and len(self.shop_seen) < 8:
            desired = candidates[0]
            title, price = desired["title"], desired["price"]
            row, direction = inv.locate(desired, current)
            if direction:
                self.phase("查找商品", f"{title}，重新定位商品行")
                start, end = (545, 230) if direction > 0 else (230, 545)
                self.swipe(965, start, 965, end, 350)
                return
            if not row:
                self.shop_seen.add(signet_key(title))
                self.phase("跳过商品", f"未能再次核对 {title} 及标价")
                return
            y = row["y"]
            log_candidates(self.output, self.state, "商店", ranked, chosen=title, coins=coins)
            self.phase("选择商品", f"{title}，{desired['reason']}，标价 {price}，持有 {coins} 银币")
            if not shop_row_selected(self.frame, y):
                point = ((530, -10), (800, 8), (590, 10))[self.shop_click_misses]
                if not self.click(point[0], y + point[1], .65, hold=.14):
                    return
            self.read()
            if recover_frame(self, RunHalt):
                return
            # 滚动、动画或余额变化后不能沿用旧行号。只允许按本局银币的购买刻印按钮。
            same_item = any(compare_key(r["title"]) == compare_key(title)
                            and r["price"] == price and abs(r["y"]-y) <= 20
                            and shop_row_selected(self.frame, r["y"])
                            for r in shop_rows(self.items))
            if (self.in_shop() and same_item and read_shop_coins(self.items) == coins
                    and self.click_text('^购买刻印$',[970,610,310,110],.8,hold=.22)):
                self.shop_pending = (title, coins, price, time.monotonic())
                self.shop_revealed_sale = False
                self.shop_unchanged = 0
                self.shop_click_misses = 0
            else:
                self.shop_click_misses += 1
                if self.shop_click_misses >= 3:
                    self.shop_click_misses = 0
                    self.shop_seen.add(signet_key(title))
                    self.phase("跳过商品", f"连续 3 次未确认 {title} 选中边框、标价或购买按钮")
                    self.save(True)
            return
        self.leave_shop(f"已检查 {len(inv.goods)} 件商品，剩余 {coins} 银币")

    def low_clear(self, score):
        if not self.state.role_verified or not self.state.build_verified or self.state.total not in (17, 18):
            return False
        if self.verified_difficulty:
            return low_score_matches(score, self.verified_difficulty)
        return self.reduced_run and score in REDUCED_CLEAR_SCORES

    def exit_verified(self):
        return (getattr(self, "final_clear", False) and getattr(self, "final_exit", False) and not self.state.trial
                and self.state.floor == 18 and self.state.total in (17, 18)
                and self.state.role_verified and self.state.build_verified
                and type(self.clear_score) is int
                and (self.clear_score >= SCORE_TARGET or self.low_clear(self.clear_score)))

    def navigate_after_battle(self):
        """禁用态会令 arena() 返回 False，两个战后分支都需核对首领得分并离开商店。"""
        if not self.combat.release(self.context):
            raise RunHalt("寻路前未能松开普攻")
        if time.monotonic() < self.await_reward_until:
            self.phase("等待领奖", "战后对话及刻印出现前保持当前朝向")
            return
        if self.state.floor == 17 and not self.final_clear:
            score = read_score(self.items)
            low_clear = (self.low_clear(score) and self.boss_entry_score is not None
                         and 0 < self.boss_entry_score < score and read_floor(self.items) in ((17, 17), (17, 18)))
            if score is not None and (score >= SCORE_TARGET or low_clear):
                self.clear_score = score
                self.final_clear = True
                self.phase("深层序列首领已击败", "任选一个英桀门进入后退出结算")
        if self.shop_exit_steps:
            self.motion.walk(self.context, 0, .25, dy=76)
            self.shop_exit_steps -= 1
            return
        self.navigate()

    def result_matches(self, score):
        return settlement_matches(self.items, self.text, score, self.verified_difficulty)

    def resume_settlement(self):
        """检查点只能续接已在显示的结算画面，不能用旧局状态放弃新的挑战。"""
        pending = self.pending_settlement
        saved = pending.get("state", {})
        if ((saved.get("role"), saved.get("variant"), saved.get("floor")) != (
                self.state.role, self.state.variant, 18)
                or ("requested_at" in pending and not 0 <= time.time() - pending["requested_at"] < 600)
                or read_floor(self.items) or stage_pause_page(self.text)
                or any(t in self.text for t in ("抵达层数", "当前挑战进度", "是否放弃", "直接结算",
                                               "重新挑战本层", "选择刻印", "购买刻印", "传送锚点"))):
            self.pending_settlement = None
            return False
        difficulty = pending.get("verified_difficulty", "")
        result = settlement_matches(self.items, self.text, pending.get("score"), difficulty)
        lobby = ("命定的歧路" in self.text and "深层序列" in self.text
                 and not any(marker in self.text for marker in (
                     "点击空白处关闭界面", "是否放弃", "当前挑战进度", "挑战积分", "抵达层数")))
        if not (result or (lobby and pending.get("result_seen"))):
            # 首帧可能是黑屏、成绩动画或透出的大厅。等待完整成绩，不让旧记录覆盖新关卡。
            if (lobby or not self.text or any(t in self.text for t in
                    ("点击空白处关闭界面", "挑战积分", "挑战成功", "挑战结束"))):
                if time.monotonic() - self.progress_at > 35:
                    raise RunHalt("未能恢复与检查点匹配的成绩，已保留现场")
                self.phase("恢复结算", "等待本局成绩或已验证的大厅")
                self.stop_event.wait(.4)
                return True
            return False
        self.pending_settlement = None
        self.verified_difficulty = difficulty
        self.state.role_verified = saved.get("role_verified") is True
        self.state.build_verified = saved.get("build_verified") is True
        self.state.floor, self.state.total = 18, saved.get("total", 17)
        self.settlement_requested = self.final_clear = True
        self.clear_score = pending.get("score", SCORE_TARGET)
        self.settlement_result_seen = bool(pending.get("result_seen"))
        return False

    def save_settlement(self):
        data = {"requested_at": time.time(), "state": self.state.to_dict(),
                "verified_difficulty": self.verified_difficulty,
                "score": self.clear_score, "result_seen": self.settlement_result_seen}
        _write_snapshot(self.checkpoint, data)

    def finish_trial(self, entered, message):
        self.state.result = "试跑已进店" if entered else "试跑未进店"
        self.phase(self.state.result, message)
        raise RunHalt(message)

    def trial_leave(self, family):
        if family not in gate_order(self.state) or self.trial_shop_floor == self.state.floor:
            self.finish_trial(False, "目标不在试跑允许范围，停止传送")
        self.trial_departure = self.state.floor
        self.trial_shop_floor = self.state.floor + 1 if family == "商店" else None
        self.trial_panel_retry = time.monotonic() + GATE_CLICK_CHECK_S

    def trial_find_stall(self):
        """进过商店门或到达第九层之后，只接近本层摊位，不再操作传送门。"""
        if not self.nav_started:
            self.nav_started = time.monotonic()
        turn_limit = 8 if self.state.floor == TRIAL_LAST_FLOOR else 16
        if self.turns >= turn_limit or self.nav_steps >= 30 or time.monotonic() - self.nav_started > 95:
            self.finish_trial(False, f"第 {self.state.floor} 层未确认商店摊位，已停止，未进入下一层")
        if not self.approach_merchant(self.detect_gates()):
            self.phase("寻找商店摊位", "仅允许打开本层商店")
            self.swipe(900, 301, 700, 301, 320)
            self.turns += 1

    def trial_guard(self):
        """商店需用商店页复核。等待过图时不能沿用上一层的战斗权限。"""
        if shop_page(self.items):
            self.finish_trial(True, "已核对购买和升级刻印页，未购买、未结算")
        if any(t in self.text for t in ("购买刻印", "升级刻印", "本次刷新消耗", "菲莉丝的小饼干")):
            self.phase("复核商店页面")
            if time.monotonic() - self.progress_at > 35:
                self.finish_trial(False, "商店页面标志不完整，未点击")
            return True
        if any(t in self.text for t in ("当前挑战进度", "直接结算", "继续挑战", "是否放弃", "重新挑战本层",
                                        "抵达层数-减负层", "开始战斗", "点击空白处关闭界面",
                                        "签到奖励", "挑战结束", "挑战得分", "领取奖励")):
            raise RunHalt("试跑仅接管普通战斗关内，保留当前画面")
        observed = read_floor(self.items)
        floor = observed[0] if observed else 0
        # 浅色背景偶尔截断 1/17 末位。重读期间不更新层数，也不允许移动或战斗。
        if observed == (1, 1) and self.state.floor in (0, 1):
            self.truncated_floor_reads = getattr(self, "truncated_floor_reads", 0) + 1
            if self.truncated_floor_reads <= 3:
                self.phase("试跑复核楼层", "楼层总数不完整，等待下一帧")
                return True
        elif observed:
            self.truncated_floor_reads = 0
        if max(floor, self.state.floor) > TRIAL_LAST_FLOOR or (observed and observed[1] not in (17, 18)):
            raise RunHalt("已超出试跑层数或楼层标志异常，禁止战斗与继续传送")
        if self.trial_shop_floor and max(floor, self.state.floor) > self.trial_shop_floor:
            raise RunHalt("已越过预期商店楼层，停止所有关内操作")
        if observed and floor != self.state.floor:
            if time.monotonic() - self.progress_at > 40:
                self.finish_trial(False, "未能复核切层结果，已停止传送")
            self.phase("试跑复核楼层")
            return True
        if self.trial_shop_floor == self.state.floor:
            # 进店前可能先触发帕朵对话。试跑在主流程之前截获画面，
            # 必须在这里处理对话，不能继续追踪背景里仍可见的摊位。
            confirm = "跳过剧情" in self.text and "确认" in self.text
            if self.story_page() or confirm:
                if confirm:
                    if self.story_attempts >= 4:
                        self.finish_trial(False, "商店对话确认未生效，已停止")
                    self.story_attempts += 1
                self.frontend()
                self.merchant_wait_until = time.monotonic() + SHOP_OPEN_WAIT_S
                return True
            if time.monotonic() < self.merchant_wait_until:
                self.phase("等待商店页面")
                self.stop_event.wait(.25)
                return True
            if self.merchant_attempts and not observed and not self.find(TRIAL_STALL_TEXT, [620, 150, 640, 360]):
                if time.monotonic() - self.progress_at > 35:
                    self.finish_trial(False, "商店交互后未确认对话或商店页，已停止")
                self.phase("等待商店页面")
                return True
            self.story_attempts = 0
            self.trial_find_stall()
            return True
        # 摊位交互浮窗可能挡住楼层。未核对新楼层时只接受摊位与交互文字同时出现。
        if (not observed and self.state.floor >= 3 and not self.find("前往", [620, 150, 640, 360])
                and self.find(TRIAL_STALL_TEXT, [620, 150, 640, 360])):
            detections = self.detect_gates()
            if any(g.get("cls_index") == 13 and g.get("score", 0) >= .5 for g in detections):
                return self.approach_merchant(detections)
        if self.trial_departure == self.state.floor:
            if self.enter_pending is not None:
                return self.wait_gate_entry()
            if observed and "请选择下一层" in self.text and "传送锚点" in self.text and (
                    time.monotonic() >= self.trial_panel_retry):
                self.trial_departure = self.trial_shop_floor = None
            else:
                if time.monotonic() > self.trial_panel_retry + GATE_LOAD_WAIT_S:
                    self.finish_trial(False, "锚点交互后未能复核楼层，已停止传送")
                return True
        if not self.state.floor and ("传送锚点" in self.text or (
                self.signet_page() and not any(t in self.text for t in ("祝福", "专属", "真我的刻印")))):
            if time.monotonic() - self.progress_at > 35:
                self.finish_trial(False, "无法确认当前楼层，保留锚点或普通刻印界面")
            return True
        return False

    def step(self):
        self.read()
        if self.stopped() or recover_frame(self, RunHalt):
            return
        if self.state.trial:
            self.update_floor()
            if self.trial_guard(): return
        if "是否放弃并结算" in self.text and not self.exit_verified():
            raise RunHalt("检测到放弃确认框，已停止并保留本局进度")
        # 币满弹窗会透出大厅和成绩页。先关前景再核对，不在这一帧交给周常或补刷。
        if (not self.state.trial and "锈蚀之徽" in self.text and "上限" in self.text
                and not any(word in self.text for word in ("是否放弃", "直接结算", "继续挑战"))):
            self.phase("关闭奖励提示")
            if not self.click_text("^(确定|确认)$", [300, 280, 700, 300]):
                self.stop_event.wait(.4)
            return
        if getattr(self, "pending_settlement", None) and self.resume_settlement():
            return
        # 真实的失败提示与首领开场的「超时会导致战斗失败」分开处理。
        banner = "超时" not in self.text and self.find("^(战斗失败|挑战失败)$")
        if not self.state.trial and not self.settlement_requested:
            if self.retry.started is not None:
                self.retry_defeat(banner=bool(banner and not self.retry.requested and not self.arena()))
                return
            if "重新挑战本层" in self.text and "直接结算" in self.text:
                self.frontend()
                return
            if self.find("^重新挑战本层$", [700, 600, 290, 110]):
                self.retry_defeat()
                return
            if ("重新挑战本层" in self.text or ("直接结算" in self.text
                    and "当前挑战进度" not in self.text and "继续挑战" not in self.text)):
                raise RunHalt("未单独识别重试和结算按钮，已保留本局进度")
            if banner and not self.arena():
                self.retry_defeat(banner=True)
                return
        if not self.settlement_requested and ("当前挑战进度" in self.text or
                ("直接结算" in self.text and "继续挑战" in self.text)):
            self.frontend()
            return
        if "抵达层数-减负层" in self.text:
            self.reduced_hud = True
            # 从中途的刻印/锚点卡片接管时，楼层已知，直至回到场地才出现减负标签。
            if self.state.floor <= 7 and any(i["box"][0] < 310 and i["box"][1] < 75
                    and "抵达层数-减负层" in normalize_stage_text(i["text"]) for i in self.items):
                self.reduced_run = True
            # 开场横幅包含“直接选择刻印”，但没有卡片和重置按钮。
            if self.find(r"^[减減][负負][战戰][斗鬥]$", [480, 275, 320, 105]) or "直接选择刻印" in self.text:
                if time.monotonic() - self.floor_since > 45:
                    raise RunHalt("减负战斗说明未消失，已保留现场")
                # 说明横幅有时会占满出生等待期。最后一次看到横幅后，留出选卡动画时间。
                self.reduced_intro_at = time.monotonic()
                self.phase("等待初始刻印", "等待减负战斗说明消失")
                return
        else:
            self.reduced_wait_at = None
            if read_floor(self.items):
                self.reduced_hud = False
        panel = "请选择下一层" in self.text and "传送锚点" in self.text
        if not panel and (read_floor(self.items) or self.signet_page() or "抵达层数" in self.text):
            # 一帧漏识别不能证明传送完成。只丢弃卡片，待确认换层或获得刻印才重置次数。
            self.reset_panel(keep_attempts=True)
        if not self.state.trial:
            self.update_floor()
        if self.recover_gate_pause(): return
        # 从商店或列表打开的术语详情会透出底层按钮。先关前景，再重新识别。
        if signet_detail_open(self.items):
            self.detail_attempts += 1
            if self.detail_attempts > 3:
                raise RunHalt("刻印术语弹层关闭 3 次未成功，已保存现场")
            self.phase("关闭刻印详情", "检测到详情弹层，返回当前流程")
            controller = self.context.tasker.controller
            if not controller.post_click_key(27 if DesktopInput.available(self.context) else 4).wait().succeeded:
                self.click_text("^[Xx×]$", [1180, 0, 100, 85], .5)
            self.stop_event.wait(.5)
            return
        self.detail_attempts = 0
        if owned_signet_page(self.items):
            self.sync_owned()
            return
        if not self.state.floor and shop_page(self.items):
            # 商店页不显示本局角色和楼层。先回到摊位核对 HUD，再按配置进店从顶部扫描。
            if self.resume_shop_attempts >= 3:
                raise RunHalt("商店接管未能回到关内，未发起购买")
            self.resume_shop_attempts += 1
            self.phase("接管关内商店", "先回到摊位核对本层角色和刻印，再重新扫描商品")
            if self.keyboard_layout() and self.resume_shop_attempts != 2:
                controller = self.context.tasker.controller
                if self.stopped(): return
                try:
                    if not controller.post_key_down(27).wait().succeeded:
                        raise RunHalt("商店接管时未能按下 Esc")
                    self.stop_event.wait(.15)
                finally:
                    if not controller.post_key_up(27).wait().succeeded:
                        raise RunHalt("商店接管时未能松开 Esc")
                self.stop_event.wait(1)
            else:
                self.click(52, 30, 1)
            return
        if self.wait_signet_intro(): return
        if self.commit_signet(): return
        # 额外刻印机会结束后可能马上播放剧情提示。提示正文里会带有
        # “选择刻印”，如果先走刻印分支会因没有选项卡片而原地空转。
        if self.story_page():
            self.frontend()
            return
        self.story_attempts = 0
        if "跳过剧情" in self.text and "确认" in self.text:
            self.frontend()
            return
        if '点击空白处关闭界面' in self.text:
            if not self.settlement_requested and ("挑战积分" in self.text or "挑战成功" in self.text):
                raise RunHalt("缺少匹配的本局结算记录，保留成绩页")
            if self.settlement_requested and self.result_matches(self.clear_score):
                self.settlement_result_seen = True
                self.save_settlement()
                self.phase("确认挑战成功", f"已核对成绩页：{self.clear_score} 分")
            else:
                if self.settlement_requested and not self.settlement_result_seen:
                    if self.settlement_animation_waits >= 3:
                        raise RunHalt(f"未核对到 {self.clear_score} 分，已保留成绩页")
                    self.settlement_animation_waits += 1
                    self.phase('等待成绩动画', '等待完整成绩文字出现再关闭')
                    self.stop_event.wait(1.2)
                    return
                self.phase('关闭奖励或成绩提示')
            self.click(640,650,.8)
            self.progress_at=time.monotonic()
            return
        # 在用户指定的额外英桀房间恢复时，也执行「进入后直接退出」。
        observed = read_floor(self.items)
        in_extra_room = self.state.floor == 18 and observed in ((18, 17), (18, 18))
        if (self.state.floor == 18 and self.final_clear and not self.final_exit
                and not self.settlement_requested and "战况报告" not in self.text):
            if time.monotonic() - self.floor_since > 15:
                raise RunHalt("未核对到英桀房间及通关积分，已保留现场")
            self.phase("复核通关积分", f"等待英桀房间显示 {self.clear_score} 分")
            return
        if in_extra_room and not self.final_clear and not self.state.trial and not stage_pause_page(self.text):
            # 直接在第 18 层启动时，高分只作为候选。先去暂停页核对装甲与必需刻印，
            # 回到关内后再核对同分。低分必须走有首领、英桀门及进门证据的恢复链。
            score = read_score(self.items)
            if score is not None and score >= SCORE_TARGET:
                if self.extra_room_score is not None and self.extra_room_score != score:
                    raise RunHalt("额外房间积分不一致，保留本局进度")
                if self.state.role_verified and self.state.build_verified:
                    if self.extra_room_score is None:
                        self.extra_room_score = score
                        self.phase("复核通关积分", f"等待第二帧确认 {score} 分")
                        return
                    self.clear_score = score
                    self.final_clear = self.final_exit = True
                else:
                    self.extra_room_score = score
        # 只有同一楼层的门前提示持续存在才判定点击无效。
        # 黑屏、加载和新楼层待复核期间继续等待，禁止追加移动或战斗。
        if panel or self.signet_page() or ("购买刻印" in self.text and "升级刻印" in self.text):
            self.enter_pending = None
        if self.wait_gate_entry(): return
        if not self.state.floor and observed and (not self.state.trial or (not panel and not self.signet_page())):
            # 有楼层标记的选印、锚点同样要等第二帧，首个动作不能抢在楼层核对之前。
            self.phase("复核当前楼层")
            return
        in_arena = self.arena()
        # 旧失败模板实际匹配右侧「直接结算」，只能用于进入等待，不能授权点击。
        failed = (banner and (self.settlement_requested or not in_arena)) or (
            not in_arena and self.hit("往世乐土-战斗-战斗失败"))
        if self.state.trial and failed:
            raise RunHalt("试跑战斗失败，保留现场，不重试或结算")
        if failed and self.settlement_requested:
            self.phase('退出英桀挑战', '已按指定流程退出，继续到本局成绩')
            self.click(640,650,1);return
        if failed:
            self.retry_defeat()
            return
        if self.signet_page():
            if (self.reduced_run and observed and observed[0] != self.state.floor
                    and observed == getattr(self, "floor_candidate", None)):
                # 减负转层后可直接出现选印页；等下一帧复核层数，避免把新卡记入上一层。
                self.phase("复核当前楼层")
                return
            self.select_signet(); return
        if panel:
            if self.state.trial and (not self.state.floor or self.trial_departure == self.state.floor):
                raise RunHalt("试跑未确认锚点所属楼层，不连续点选")
            self.gate_panel()
            return
        # 确认框后面仍可能读到暂停菜单，先处理前景。仅已通关的额外房间允许退出。
        if self.exit_verified() and '是否放弃并结算' in self.text:
            if (observed and not in_extra_room) or read_score(self.items) not in (None, self.clear_score):
                raise RunHalt("确认框显示的楼层或积分不符，已保留本局进度")
            if not self.find('^放弃$', [300,430,340,130]):
                raise RunHalt("未辨认出结算按钮，已保留确认框")
            self.phase("确认结算")
            self.progress_at = time.monotonic()
            self.settlement_requested = True
            self.save_settlement()
            self.click_text('^放弃$',[300,430,340,130],1)
            return
        if stage_pause_page(self.text):
            self.sync_pause(); return
        if self.settlement_requested and self.final_clear and not self.settlement_result_seen:
            # 退出后大厅背景先于成绩弹层出现。加载中不按 Esc，也不点击尚未核对的成绩。
            if time.monotonic() - self.progress_at > 35:
                raise RunHalt(f"未核对到 {self.clear_score} 分成绩页，已保留现场")
            self.phase("等待成绩页", "等待减负或普通战斗的成绩动画完成")
            self.stop_event.wait(.4)
            return
        if self.settlement_requested and self.final_clear and '命定的歧路' in self.text and '深层序列' in self.text:
            self.phase('结算完成','深层序列 17 层完成，任选英桀门后退出，已返回乐土大厅')
            if getattr(self, "on_settled", None):
                self.on_settled()
            self.checkpoint.unlink(missing_ok=True)
            self.state.result = "通关"
            raise RunHalt('已完成深层序列并按指定方式退出结算')
        if self.frontend():
            self.progress_at = time.monotonic(); return
        if self.final_exit and not self.settlement_requested and in_extra_room:
            self.phase("进入英桀房间后退出")
            self.click(43,36)
            return
        if in_extra_room and not self.final_clear and self.state.role_verified and self.state.build_verified:
            raise RunHalt("未确认第 17 层通关积分，保留额外房间现场")
        if self.in_shop():
            self.shop();return
        if not self.state.trial and not self.shop_done and time.monotonic() < self.merchant_wait_until:
            self.phase("等待商店页面", "摊位已交互，等商店加载后再操作")
            self.stop_event.wait(.25)
            return
        if self.state.trial and (not self.state.floor or self.trial_departure == self.state.floor):
            if time.monotonic() - self.progress_at > 40:
                raise RunHalt("试跑未确认新楼层，停止战斗和传送")
            self.phase("试跑复核楼层")
            return
        if not in_arena and ("挑战结束" in self.text or self.hit("往世乐土-战斗-战绩结算") or self.hit("往世乐土-成绩结算")):
            self.phase("结算")
            self.save(True)
            if self.final_clear:
                self.click_text("确定|确认|返回|完成", [280,540,760,180])
                return
            raise RunHalt("挑战已结束，但未确认完成全部楼层；保留结算现场")
        if not self.state.trial and self.state.floor >= self.state.total and self.hit("往世乐土-打完了"):
            self.phase("最终结算")
            result=self.hit("往世乐土-打完了");x,y,w,h=result.box
            self.click(x+w/2,y+h/2,1)
            return
        # 出生动画中攻击键会短暂消失，楼层文字仍在。战斗与待机 HUD 共用等待期。
        if (self.initial_signet_stage() and not self.state.build_verified and not self.state.acquired
                and not self.final_exit
                and time.monotonic() - max(self.floor_since, getattr(self, "reduced_intro_at", 0)) < INITIAL_SIGNET_GRACE_S
                and (in_arena or "抵达层数" in self.text or observed == (1, self.state.total))):
            self.phase("等待初始刻印", "等待出生动画和初始专属选择")
            return
        if in_arena:
            if (self.state.floor == 17 and "奔狼的领主" in self.text and "免疫" in self.text
                    and self.profile().get("damage_type") == "冰冻"):
                self.wolf_immunity_reads += 1
            self.progress_at = time.monotonic()
            self.wait_stuck = 0
            if (self.state.floor == 0 or (self.fresh_run and self.state.floor == 1
                    and not self.state.build_verified)) and not self.final_exit:
                self.phase('等待初始刻印','等待出生动画与初始专属选择')
                if time.monotonic()-self.floor_since>45:raise RunHalt('出生后 45 秒仍未出现初始刻印，现场已保存')
                return
            if self.final_exit:
                self.phase('进入英桀房间后退出');self.click(43,36);return
            if not self.state.role_verified or not self.state.build_verified:
                self.open_check_pause()
                return
            if self.state.floor == 18 and not self.final_clear and not self.state.trial:
                raise RunHalt("未确认第 17 层通关积分，保留额外房间现场")
            post_battle = self.hit("乐土自动-刷新门")
            # 第 16 层靠近摊位时仍能连续读到生命与按键。已确认在购物时不重启连招。
            at_shop = (self.state.floor in self.state.shop_visits
                       or (self.merchant_steps > 0 and self.merchant_lost < 4))
            self.active_hud_frames = 0 if post_battle or at_shop else self.active_hud_frames + 1
            if at_shop:
                self.battle_finished = True
            elif self.active_hud_frames >= 3:
                self.battle_finished=False
            if self.battle_finished or post_battle:
                if not self.peace_since: self.peace_since=time.monotonic()
                if time.monotonic()-self.peace_since<1.2:
                    self.phase("等待领奖", "等战后界面稳定"); return
                self.battle_finished = True
                self.navigate_after_battle(); return
            if self.score_reward_pending(observed):
                self.phase("等待领奖", "得分上升或楼层已保存，暂停出招等候战后画面")
                return
            self.peace_since=0
            self.target = None; self.state.target=""; self.turns = self.nav_steps = 0
            if time.monotonic()-self.floor_since > 360:
                raise RunHalt("本层战斗超过 6 分钟，可能输出不足或未能接敌")
            mode = "按饮焰层数和技能状态出招" if (
                self.state.variant == "elysian_coraliedragon" and self.keyboard_layout()) else "按角色出招表"
            if self.state.variant == "elysian_huashang" and self.state.keyboard_ultimate:
                mode = "持续使用武器技，按能量和技能状态穿插必杀"
            if self.state.variant == "elysian_peregrinesword" and self.state.keyboard_ultimate:
                mode = "按生命、能量和技能状态释放必杀，闪避接武器"
            if self.state.variant == "elysian_heliareborn" and self.state.keyboard_ultimate:
                mode = "按生命、能量和必杀状态出招，低血量时必杀后长按普攻"
            if self.state.variant == "elysian_mei" and self.state.keyboard_ultimate:
                mode = "四次普攻起手，按必杀亮起状态出招，未亮继续普攻"
            self.phase("战斗", f"{self.state.role}·{self.required_signet()}：{mode}")
            sp, capacity = self.remember_battle_status()
            guard_from = time.monotonic()
            if guard_from - getattr(self, 'combat_capture_at', 0) >= 8:
                self.save(True)
                self.combat_capture_at = time.monotonic()
            self.combat_args.custom_action_param.update(
                floor=self.state.floor,
                sp=sp if self.state.variant == "elysian_huashang" else None,
                sp_capacity=capacity if self.state.variant == "elysian_peregrinesword" else None,
                acquired=[name for name in self.profile()["signet_plan"]["exclusive"] if self.state.has(name)]
            )
            if not self.combat.run(self.context, self.combat_args) and not self.stopped():
                raise RunHalt("角色出招失败，已停止并保留现场，请检查输入节点和控制器")
            # 魔龙喷吐后仍有一段暗场，从出招结束开始保护镜头，避免在首领演出中找门。
            if self.state.variant == "elysian_coraliedragon":
                guard_from = time.monotonic()
            self.await_reward_until = guard_from + 8
            return
        # 关卡 HUD 存在但不在战斗（减负层待命、刚选完刻印）：
        # 先做一次角色/刻印校验（暂停菜单），确认无误再去寻路，避免带错配置跑图。
        if "抵达层数" in self.text or (observed and observed[0] == self.state.floor
                                      and (self.battle_finished or self.hit("乐土自动-刷新门"))):
            self.progress_at = time.monotonic()
            if not self.state.role_verified or not self.state.build_verified:
                self.open_check_pause()
                return
            if "抵达层数-减负层" in self.text and 1 <= self.state.floor < 7:
                # 选锚点和下一张刻印之间会短暂露出场地，第 7 层才需走向实体门。
                if getattr(self, "reduced_wait_at", None) is None:
                    self.reduced_wait_at = time.monotonic()
                if time.monotonic() - self.reduced_wait_at < 8:
                    self.phase("等待减负选项", "等待刻印或传送锚点面板")
                    return
            self.navigate_after_battle()
            return
        if time.monotonic()-self.progress_at > 35:
            # 等待画面长时间不动：先按一次 Esc 退出可能存在的残留弹层，再重试；
            # 连续两次仍无进展才停止，避免减负层/过场被误判为未知画面。
            if self.wait_stuck < 2:
                self.wait_stuck += 1
                self.progress_at = time.monotonic()
                self.phase("等待画面", f"长时间无变化，按 Esc 尝试推进（{self.wait_stuck}/2）")
                self.context.tasker.controller.post_click_key(27 if DesktopInput.available(self.context) else 4).wait()
                self.stop_event.wait(.8)
                return
            raise RunHalt("当前画面连续 35 秒未能识别，已停止并保存截图")
        self.phase("等待画面", "加载、对话或界面切换")

    def run(self, context, argv):
        self.context = context
        raw_params = getattr(argv, "custom_action_param", None)
        if isinstance(raw_params, str):
            try:
                params = json.loads(raw_params or "{}")
            except json.JSONDecodeError:
                params = {}
        else:
            params = raw_params or {}
        if not isinstance(params, dict):
            params = {}
        allowed = ("role", "variant", "exclusive_priority", "buff_priority", "gate_priority",
                   "disabled_families", "shop_enabled", "signet_priority", "trial", "shop_after")
        settings = {key: params[key] for key in allowed if key in params}
        settings.setdefault("shop_after", [7, 15])
        self.state = RunState(**settings)
        difficulty = params.get("verified_difficulty")
        self.start_difficulty = difficulty if isinstance(difficulty, str) and difficulty in DIFFICULTIES else ""
        self.verified_difficulty = self.start_difficulty
        self.boss_entry_score = self.extra_room_score = None
        self._recovery = None
        self.check_pause_tries = self.check_pause_at = 0
        if self.state.variant in ("elysian_bianli", "elysian_huashang", "elysian_mei"):
            self.state.keyboard_ultimate = self.combat.weapon_ultimate_keyboard(context)
        elif self.state.variant == "elysian_heliareborn":
            self.state.keyboard_ultimate = self.combat.helia_keyboard(context)
        elif self.state.variant == "elysian_peregrinesword":
            self.state.keyboard_ultimate = self.combat.peregrine_keyboard(context)
        self.trial_shop_floor = self.trial_departure = None
        self.trial_panel_retry = 0
        if self.state.trial:
            self.state.shop_enabled = False
        profile = CHARACTER_PROFILES.get(self.state.role, {}).get("variants", {}).get(self.state.variant)
        if not profile:
            # 角色/流派未适配时给出可读原因，避免后续按索引取档案时抛 KeyError。
            self.state.result = "需要处理"
            self.state.reason = f"角色或流派尚未适配：{self.state.role} / {self.state.variant}"
            self.report(self.state.reason)
            return False
        self.fresh_run = False
        self.truncated_floor_reads = 0
        self.detail_attempts = 0
        self.floor_candidate=None;self.floor_candidate_reads=0;self.active_hud_frames=0
        self.output=self.root/"development-notes"/"runs"/time.strftime("%Y%m%d-%H%M%S")
        self.output.mkdir(parents=True,exist_ok=True)
        self.progress_at=self.floor_since=time.monotonic()
        self.target=self.enter_pending=self.pending_signet=None
        self.frame_target=None;self.frame_lost=0
        self.shop_done=False
        self.shop_seen=set();self.shop_pending=None;self.shop_exit_steps=0
        self.shop_returns = self.merchant_attempts = self.merchant_steps = self.merchant_lost = 0
        self.merchant_wait_until = 0.
        self.inventory = ShopInventory()
        self.families_path = self.root / "development-notes" / f"signet-families-{self.state.variant}.json"
        load_families(self.state, self.families_path)
        self.shop_read_misses = self.shop_click_misses = self.choice_misses = 0
        self.shop_steps=0
        self.shop_passing=False
        self.final_clear=False
        self.clear_score = None
        self.final_gate_clicked=self.final_exit=False
        self.settlement_requested=False
        self.settlement_result_seen=False
        self.settlement_animation_waits=0
        self.pending_settlement = None
        self.retry = FloorRetry()
        self.checkpoint=self.root/('development-notes/pending-settlement-assistant.json' if getattr(self, 'stage_only', False) else 'development-notes/pending-settlement.json')
        self.last_frame = None
        if not self.state.trial:
            self.pending_settlement = pending_settlement(self.checkpoint, self.state.role, self.state.variant)
        self.motion.state = self.state
        self.signet_preview, self.signet_waits = (), 0
        self.choice_signature="";self.choice_at=0;self.choice_empty=0;self.wait_stuck=0;self.enter_at=0;self.build_signature="";self.peace_since=0;self.battle_finished=False;self.nav_started=0
        self.enter_attempts = self.enter_failure_reads = 0
        self.enter_recovery = 0
        self.gate_pause_used = False
        self.gate_recovery_phase = None
        self.gate_recovery_at = 0
        self.reduced_run = self.reduced_hud = False
        self.resume_identity = None
        self.reset_steering()
        self.prompt_missing = 0
        self.nav_steps=self.turns=self.exclusive_refresh=self.build_scrolls=self.lost_frames=self.nav_recoveries=0
        self.combat_args = SimpleNamespace(task_detail=argv.task_detail, custom_action_param={
            "character": self.state.role, "variant": self.state.variant, "confirmed_signet": self.required_signet()})
        try:
            self.context = guard_stage(context, self)
            while not self.stopped():
                guarded_step(self, RunHalt)
                self.stop_event.wait(.15)
            self.state.result = "已停止"
            self.state.reason = "收到停止请求" if self.stop_event.is_set() else "任务框架已请求停止"
        except RunHalt as exc:
            self.state.reason=str(exc)
            if self.state.result != "通关" and self.state.result not in self.trial_results:
                self.state.result="需要处理"
            self.report(self.state.reason)
        except Exception as exc:
            traceback.print_exc()
            self.state.result="异常停止";self.state.reason=f"{type(exc).__name__}: {exc}"
            self.report(self.state.reason)
        finally:
            if not self.combat.release(context):
                self.report("警告：未能松开普攻，请手动检查输入状态")
            try:
                context.tasker.controller.post_touch_up().wait()
            except Exception as exc:
                self.report(f"清理摇杆输入失败：{exc}")
            self.save(True)
            self.report(f"{self.state.result}：{self.state.reason}。记录：{self.output.name}")
        return self.state.result == "通关" or self.state.result in self.trial_results


class AssistantElysianRun(ElysianRun):
    """原助手和集成验证共用入口，停止状态由框架传递。"""
    def __init__(self):
        super().__init__(threading.Event(), lambda msg: print(msg, flush=True),
                         lambda frame: None, Path(__file__).resolve().parents[3])

    def run(self, context, argv):
        self.stop_event.clear()
        try:
            return super().run(context, argv)
        finally:
            if self.state.result != "通关" and self.state.result not in self.trial_results and not self.state.trial:
                ElysianPause().run(context, argv)


class ElysianPause(CustomAction):
    def run(self, context, argv):
        try:
            controller=context.tasker.controller
            controller.post_touch_up().wait()
            frame=controller.post_screencap().wait().get()
            if frame is None:return False
            active=context.run_recognition("战斗逻辑-战斗中",frame)
            hud=context.run_recognition("角色战斗-生命HUD",frame)
            if active and active.hit and hud and hud.hit:
                # 桌面端失焦也可能触发外层停止。PrintWindow 仍会返回游戏 HUD，
                # 但 Seize 的收尾点击此时可能落在别的前台窗口。
                if DesktopInput.available(context):
                    from .DesktopExit import focused, game_window
                    hwnd = game_window()
                    if not hwnd or not focused(hwnd):
                        print("停止时游戏不在前台，已释放输入，跳过暂停点击", flush=True)
                        return False
                return controller.post_click(43,36).wait().succeeded
            return True
        except Exception: return False
