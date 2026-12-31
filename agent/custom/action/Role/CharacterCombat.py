"""短周期角色执行器。安卓逐动作检查 HUD，桌面限制连续出招的最长时间。"""
import json
import math
import re
import time
from collections import deque

import numpy as np
from maa.custom_action import CustomAction
from ...utils import DesktopInput, MoveInput
from ...utils.ElysianFocus import check_combat_focus
from ...utils.CoralieDragonVision import read_dragon_hud
from ...utils.ElysianHeliaHud import helia_hud
from ...utils.ElysianBianli import BianliCast, energy as bianli_energy
from ...utils.ElysianPeregrineHud import peregrine_hud
from ...utils.PeregrineRotation import PeregrineRotation
from ...utils.CharacterProfiles import CHARACTER_PROFILES, MUMU_TOUCH_ACTIONS

# 安卓端（模拟器）只能走触摸坐标；桌面端资源包会提供 角色战斗-按键-<动作> 节点改用键码。
TOUCH_NODE = "角色战斗-触摸"
# 长按使用独立触摸点：周期性点按走 contact=0，其 touch_up 会把同一 touch 的按住一起抬起。
HOLD_CONTACT = 1
# 按住期间定期刷新一次（松开→立即重按）：修复误判战斗后"幽灵按住"导致下一层不普攻。
HOLD_REFRESH_S = 5.0
# 桌面截图识别代价高，但长连招不能一直使用开场帧（重机一轮超过三秒）。
DESKTOP_HUD_TTL_S = 0.5
_SUSTAIN_ATTACK = object()
_DRAGON = object()
_MEI = object()
_HELIA = object()
_PEREGRINE = object()
# 短按必杀后有一段全屏演出，此时只观察，不能抢按武器打断喷吐。
DRAGON_PROMPT_WAIT_S = 2.4
DRAGON_BURST_S = 2.8
DRAGON_HOLD_LIMIT_S = 3.8
# 桌面复用对应按键的映射，安卓复用对应按钮坐标。
TIMED_HOLDS = {
    "branch": ("attack", "branch_hold_ms", 520),
    "hold_weapon": ("weapon", "hold_weapon_ms", 650),
    "hold_ultimate": ("ultimate", "hold_ultimate_ms", 650),
}


def support_charged(text):
    """只认完整的两段相同读数，兼容 PC 上 600/600 被读成 G00/600 等情况。"""
    value = "".join(text.split()).upper().replace("／", "/")
    if "/" in value:
        value = value.replace("G", "6").replace("O", "0")
    return bool(re.fullmatch(r"([1-9]\d{1,3})[/47]\1", value))


def keyboard_ultimate_ready(image, *, huashang=False, check_controls=True):
    """遍历、华裳和悬光的纯键盘 I 图标。能量充足时必杀仍可能在冷却。"""
    if getattr(image, "shape", ()) != (720, 1280, 3):
        return False
    # 第 8 层结束后亮色地面透出，先确认还在显示 I 键的深色键帽。
    if np.count_nonzero(image[596:601, 1200:1216].max(axis=2) < 155) < 35:
        return False
    # 武器连招的部分动作中 I 仍亮而 U、J 同时灰掉，先等动作恢复。
    if (check_controls and np.count_nonzero(image[559:606, 1096:1143].min(axis=2) > 210) < 90
            and np.count_nonzero(image[628:675, 1179:1226].min(axis=2) > 210) < 90):
        return False
    button = image[518:591, 1170:1243].astype(np.int16)
    y, x = np.ogrid[-36:37, -36:37]
    d2 = x*x + y*y
    center = d2 < 24**2
    rim = (d2 >= 30**2) & (d2 <= 35**2)
    blue, green, red = button.transpose(2, 0, 1)
    white = button.min(axis=2) > 210
    gold = (red > 198) & (red - blue > 32) & (green > blue)
    # 华裳的外环在闪动时白色弧段较短，仍需同时读到金色底和白色图案。
    return (np.count_nonzero(white & rim) > (140 if huashang else 160)
            and np.count_nonzero(white & center) > 110
            and np.count_nonzero(gold & center) > 550)


def support_disabled(context, image):
    """刷新门饰品在战斗中仍可能满充能，纯键盘 F 按钮会显示灰色禁止图标。"""
    if getattr(image, "shape", ()) != (720, 1280, 3):
        return False
    node = context.get_node_data("角色战斗-按键-elysian_support") or {}
    action = node.get("action")
    params = action.get("param", {}) if isinstance(action, dict) else node
    if params.get("key") not in (70, [70]):
        return False

    # 按钮中心 (1049, 529)。外侧金色充能环在两种状态下都亮，只检查内部圆圈和斜杠。
    button = image[506:553, 1026:1073]
    # 已亮起的助战技能有大片白色纹样，有些纹样也会穿过圆心。
    if np.mean(button.min(axis=2) > 220) > .1:
        return False
    icon = button.mean(axis=2)
    y, x = np.ogrid[-23:24, -23:24]
    radius = np.hypot(x, y)
    diagonal = np.abs(x + y + 1)
    ring = icon[(radius > 17) & (radius < 20)]
    slash = icon[(radius < 14) & (diagonal <= 2)]
    background = icon[(radius < 15) & (diagonal > 5)]
    # 半透明按钮随场景变色。两笔各有六成像素比两侧底色亮至少 20 才判禁用。
    threshold = np.percentile(background, 60) + 20
    return bool(np.mean(ring >= threshold) >= .6 and np.mean(slash >= threshold) >= .6)


class CharacterCombat(CustomAction):
    def __init__(self, stop_event=None, dragon_trace=None, helia_trace=None, peregrine_trace=None):
        super().__init__()
        self.stop_event = stop_event
        self.recent_actions = deque(maxlen=10)
        self.dragon_trace = dragon_trace
        self.helia_trace = helia_trace
        self.peregrine_trace = peregrine_trace
        self.peregrine_floor = None
        self.helia_weapons = 0
        self.helia_weapon_at = None
        self.helia_floor = None
        self.bianli_pending = None
        self.input_nodes = {}
        self.input_task = None
        self.entry_progress = {}
        self.pending_up = []
        self.support_at = {}
        self.signet_check_at = {}
        self.ultimate_at = {}
        self.star_ring_at = {}
        self.dodge_at = {}
        self.target_lock_at = {}
        self.movement_at = {}
        self.movement_index = {}
        self.branch_at = {}
        self.hold_key = None
        self.hold_params = None
        self.hold_release = True
        self.hold_at = 0.0

    def _action_sent(self, action, result):
        """战败回顾只保留成功下发的动作，每次补按单独计入。"""
        if not result or not result.success:
            return False
        self.recent_actions.append(action)
        return True

    @staticmethod
    def _is_desktop(context):
        """桌面端判定：沿用 MoveInput/DesktopInput 的节点存在性检测，异常时按安卓端处理。"""
        try:
            return DesktopInput.available(context)
        except Exception:
            return False

    @staticmethod
    def _still_fighting(context, image):
        """仍在战斗：任一判据命中即可，避免单一识别抖动就停手。

        「战斗中」模板与血量 HUD 都可能偶发漏检：血量文本在低血量/特效遮挡时
        会被读成没有斜杠的串（如 "1366"），只认它会误判战斗结束导致原地站桩。
        """
        for node in ("战斗逻辑-战斗中", "角色战斗-生命HUD"):
            try:
                result = context.run_recognition(node, image)
            except Exception:
                continue
            if result and result.hit:
                return True
        return False

    def _stopped(self, context):
        check_combat_focus(context)
        return context.tasker.stopping or (self.stop_event is not None and self.stop_event.is_set())

    def _wait(self, context, seconds):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("战斗等待时长必须为非负有限数")
        deadline = time.monotonic() + seconds
        while not self._stopped(context):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            time.sleep(min(.02, remaining))
        return False

    def _battle_frame(self, context, confirm_hold=None):
        image = context.tasker.controller.post_screencap().wait().get()
        if image is None:
            raise RuntimeError("战斗截图失败")
        if not self._still_fighting(context, image) and not (confirm_hold and confirm_hold(image)):
            return None
        # 战后仍有生命条，但武器位已变成刷新门按钮，必须单独拒绝。
        disabled = context.run_recognition("角色战斗-战后禁用", image)
        return None if disabled and disabled.hit else image

    def release(self, context):
        """在离开战斗、停止或异常退出时松手。失败保留按键记录，允许外层再次清理。"""
        released_timed = self._release_timed(context)
        if self.hold_key is None:
            return released_timed
        node = "松开攻击_action"
        try:
            result = context.run_action(node, pipeline_override={
                node: {"action": {"param": self.hold_params}}
            })
            released = bool(result and result.success)
        except Exception as exc:
            print(f"CharacterCombat release stopped: {type(exc).__name__}: {exc}", flush=True)
            released = False
        if not released:
            # 任务已停止时框架可能拒绝执行节点，仍可直接让控制器抬起原键或触点。
            try:
                controller = context.tasker.controller
                if "key" in self.hold_params:
                    keys = self.hold_params["key"]
                    if isinstance(keys, int):
                        keys = [keys]
                    for key in reversed(keys):
                        if not controller.post_key_up(key).wait().succeeded:
                            return False
                elif not controller.post_touch_up(self.hold_params["contact"]).wait().succeeded:
                    return False
            except Exception as exc:
                print(f"CharacterCombat: 松开攻击失败 {exc}", flush=True)
                return False
        self.hold_key = None
        self.hold_params = None
        return released_timed

    def run(self, context, argv):
        self.hold_release = True
        try:
            success = not self._stopped(context) and self._run(context, argv)
        except Exception as exc:
            # 异常不得越过 ctypes 回调边界，否则框架可能继续高速重试。
            print(f"CharacterCombat stopped: {type(exc).__name__}: {exc}", flush=True)
            success = False
        finally:
            # 乐土调用方有 stop_event 和退出清理，可跨轮保持。独立节点若 HUD 消失
            # 可能不再重入，因此必须在本次回调结束前松开。
            if self.hold_release or self.stop_event is None:
                if not self.release(context):
                    success = False
        return success

    def _run(self, context, argv):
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
        role = params.get("character")
        variant = params.get("variant")
        profile = CHARACTER_PROFILES.get(role, {}).get("variants", {}).get(variant)
        if not profile or params.get("confirmed_signet") != profile["requires_signet"]:
            print("CharacterCombat: 角色/变体/核心刻印未确认，停止输入", flush=True)
            return False
        key = (argv.task_detail.task_id, role, variant)
        if self.pending_up and not self._release_timed(context):
            return False
        if self.input_task != key:
            self.input_nodes.clear()
            self.entry_progress.clear()
            self.input_task = key
        floor = int(params.get("floor") or 0)
        entry = profile.get("entry", [])
        completed = self.entry_progress.get(floor, 0)
        acquired = params.get("acquired")
        if not isinstance(acquired, (list, tuple, set)):
            acquired = ()
        # 多个条件满足时取配置中最靠前的一个，不依赖刻印的获取顺序。
        cycle = next((moves for name, moves in profile.get("cycle_by_signet", {}).items()
                      if name in acquired), profile["cycle"])
        desktop = self._is_desktop(context)
        adaptive = (variant == "elysian_coraliedragon" and desktop
                    and self._weapon_ultimate_keyboard(context))
        # 仅纯键盘布局有实测的饮焰与技能位置，其余布局继续用角色配置。
        actions = [_DRAGON] if adaptive else list(cycle)
        mei = variant == "elysian_mei" and desktop and self._weapon_ultimate_keyboard(context)
        if mei:
            actions = [_MEI]
        helia = variant == "elysian_heliareborn" and self.helia_keyboard(context)
        if helia:
            if self.helia_floor != (key, floor):
                self.helia_floor = (key, floor)
                self.helia_weapons = 0
                self.helia_weapon_at = None
            actions = [_HELIA]
        peregrine = variant == "elysian_peregrinesword" and self.peregrine_keyboard(context)
        if peregrine:
            if self.peregrine_floor != (key, floor):
                self.peregrine_floor = (key, floor)
                self.peregrine = PeregrineRotation(profile["desktop_ultimate_cost"])
            capacity = params.get("sp_capacity")
            if isinstance(capacity, int) and 100 <= capacity <= 999:
                self.peregrine.capacity = capacity
            actions = [_PEREGRINE]
        ring_interval = profile.get("star_ring_interval_s", 18)
        now = time.monotonic()
        keyboard_ult = (variant in ("elysian_bianli", "elysian_huashang") and desktop
                        and self._weapon_ultimate_keyboard(context))
        huashang = keyboard_ult and variant == "elysian_huashang"
        bianli = keyboard_ult and variant == "elysian_bianli"
        ultimate = profile.get("ultimate") or (keyboard_ult and profile.get("desktop_ultimate"))
        # 华裳保留能量给黄金，每层最多用一次必杀。读数不完整时继续武器循环。
        if huashang:
            sp = params.get("sp")
            due = key not in self.ultimate_at and isinstance(sp, int) and sp >= 100
        else:
            due = now - self.ultimate_at.get(key, -1000) >= profile.get("ultimate_interval_s", 15)
        if ultimate and due:
            actions.insert(0, "ultimate")
        if (profile.get("star_ring") and "star_ring" not in actions and "star_ring" not in entry[completed:]
                and now - self.star_ring_at.get(key, -1000) >= ring_interval):
            actions.insert(0, "star_ring")
        if profile.get("dodge") and now - self.dodge_at.get(key, -1000) >= profile.get("dodge_interval_s", 2.2):
            actions.insert(0, "dodge")
        if profile.get("target_lock") and now - self.target_lock_at.get(key, -1000) >= profile.get("target_lock_interval_s", 3.0):
            actions.insert(0, "target_lock")
        if profile.get("movement") and now - self.movement_at.get(key, -1000) >= profile.get("movement_interval_s", 1.8):
            # 可选的定时移动；华裳配置不启用，不能替代场景中的接敌判断。
            actions.insert(0, "movement")
        if profile.get("branch") and not profile.get("hold_attack") and now - self.branch_at.get(key, -1000) >= profile.get("branch_interval_s", 6.0):
            # 出招表中的“攻击（长按）”是分支·无声的利刃；它不能用一次
            # Click 代替，否则只会继续普通攻击而丢失高倍率分支。
            actions.insert(0, "branch")
        if profile.get("elysian_support") and now - self.signet_check_at.get(key, -1000) >= 3:
            actions.insert(0, "elysian_support")
        if now - self.support_at.get(key, -1000) >= profile["support_interval_s"]:
            actions = list(profile["opening"]) + actions
        if self.hold_key is not None and (self.hold_key != key or not profile.get("hold_attack")
                                          or completed < len(entry)):
            if not self.release(context):
                return False
        pending = self.bianli_pending
        if pending and (not bianli or (pending.key, pending.floor) != (key, floor)
                        or time.monotonic() - pending.started > 10):
            pending.log("unknown", "expired_or_new_floor")
            self.bianli_pending = pending = None
        image = self._battle_frame(context)
        if image is None:
            return True
        if (adaptive or keyboard_ult or mei or helia or peregrine) and self._refresh_gate(context, image):
            if pending:
                pending.log("unknown", "gate")
                self.bianli_pending = None
            return True
        if pending:
            self.bianli_pending = None
            image = self._bianli_verify(context, pending, image, resumed=True)
            if image is None:
                return not self._stopped(context)
        if adaptive:
            if read_dragon_hud(image).hold:
                actions = [_DRAGON]  # 喷吐中不插入助战。
        checked_at = time.monotonic()
        if self._stopped(context):
            return False
        interval = profile["interval_ms"] / 1000.0
        delays = profile.get("action_delay_ms", {})
        if profile.get("hold_attack"):
            actions = [a for a in actions if a not in ("attack", "branch")]
            # 起手动作结束后再按住攻击，防止提前打断变身或武器技。
            actions.insert(0, _SUSTAIN_ATTACK)
        pending_entry = entry[completed:]
        actions = list(pending_entry) + actions

        for index, action in enumerate(actions):
            if self._stopped(context):
                return False
            if action == "star_ring" and time.monotonic() - self.star_ring_at.get(key, -1000) < ring_interval:
                if index < len(pending_entry):
                    self.entry_progress[floor] = completed + index + 1
                continue
            # 复用预检帧。桌面端在长连招中途和读取助战充能前重新确认 HUD。
            if index and actions[index - 1] is not _SUSTAIN_ATTACK and (
                    not desktop or action is _DRAGON or action is _MEI or action is _HELIA
                    or action is _PEREGRINE or action == "elysian_support"
                    or (keyboard_ult and action == "ultimate")
                    or time.monotonic() - checked_at >= DESKTOP_HUD_TTL_S):
                image = self._battle_frame(context)
                if image is None or (keyboard_ult and self._refresh_gate(context, image)):
                    return True
                checked_at = time.monotonic()
            if keyboard_ult and action == "ultimate":
                if not keyboard_ultimate_ready(image, huashang=huashang):
                    continue  # 未亮不记冷却，下一轮重新判断，武器技继续。
                if bianli:
                    image = self._bianli_ultimate(context, key, floor, image, delays["ultimate"] / 1000)
                    if image is None:
                        return not self._stopped(context)
                    checked_at = time.monotonic()
                    continue
            if action is _DRAGON:
                return self._dragon_burst(context, profile, image)
            if action is _PEREGRINE:
                return self._peregrine_combo(context, image, profile)
            if action is _HELIA:
                return self._helia_combo(context, profile, image, (key, floor))
            if action is _MEI:
                return self._mei_combo(context, profile, image)
            if action is _SUSTAIN_ATTACK:
                if self.hold_key is not None and checked_at - self.hold_at >= HOLD_REFRESH_S:
                    if not self.release(context):
                        return False
                if self.hold_key is None and not self._press_attack(context, key):
                    return False
                if index == len(actions) - 1 and not self._wait(context, interval):
                    return False
                continue
            if action == "elysian_support":
                self.signet_check_at[key] = time.monotonic()
                charge = context.run_recognition("角色战斗-英桀助战充能", image)
                if not charge or not charge.hit or not support_charged("".join(
                        r.text for r in charge.all_results)):
                    continue
                if desktop and support_disabled(context, image):
                    continue
            if self._stopped(context):
                return False
            if action == "movement":
                if not self._move_short(context, key, profile):
                    return False
                self.recent_actions.append(action)
                self.movement_at[key] = time.monotonic()
            elif action in TIMED_HOLDS:
                if not self._timed_hold(context, action, profile):
                    return False
                if action == "branch":
                    self.branch_at[key] = time.monotonic()
            else:
                node = self._input_node(context, action)
                if node == TOUCH_NODE:
                    result = context.run_action(node, pipeline_override={
                        node: {"action": {"type": "Click", "param": {
                            "target": [*MUMU_TOUCH_ACTIONS[action], 1, 1]
                        }}}
                    })
                else:
                    result = context.run_action(node)
                if not self._action_sent(action, result):
                    return False
            print(f"CharacterCombat: {role}/{variant} {action}", flush=True)
            if index < len(pending_entry):
                self.entry_progress[floor] = completed + index + 1
            if action == "support_2":
                self.support_at[key] = time.monotonic()
            elif action in ("ultimate", "hold_ultimate"):
                self.ultimate_at[key] = time.monotonic()
            elif action == "star_ring":
                self.star_ring_at[key] = time.monotonic()
            elif action == "dodge":
                self.dodge_at[key] = time.monotonic()
            elif action == "target_lock":
                self.target_lock_at[key] = time.monotonic()
            delay = float(delays.get(action, profile["interval_ms"])) / 1000.0
            if not self._wait(context, delay):
                return False
            if keyboard_ult and action == "ultimate":
                # 第 17 层按键回执成功但 I 仍亮。等演出起始时间后只允许补按一次。
                image = self._battle_frame(context)
                if image is None or self._refresh_gate(context, image):
                    return True
                checked_at = time.monotonic()
                if keyboard_ultimate_ready(image, huashang=huashang):
                    if self._stopped(context):
                        return False
                    retry = context.run_action(node)
                    if not self._action_sent(action, retry):
                        return False
                    self.ultimate_at[key] = time.monotonic()
                    print(f"CharacterCombat: {role}/{variant} 必杀仍亮，补按一次", flush=True)
                    if not self._wait(context, delay):
                        return False
        if self._stopped(context):
            return False
        self.hold_release = False  # 动作跑完、战斗仍在：保持按住
        return True

    def _bianli_verify(self, context, cast, image, *, resumed=False):
        samples = []
        for index in range(2):
            if index:
                if not self._wait(context, .16):
                    cast.log("unknown", "stopped", samples)
                    return None
                image = self._battle_frame(context)
            if self._stopped(context) or (image is not None and self._refresh_gate(context, image)):
                cast.log("unknown", "stopped_or_gate", samples)
                return None
            if image is None or (sp := bianli_energy(image)) is None:
                # 上次实测演出约 7 秒。交回关内流程处理，恢复后只查证，绝不补发旧指令。
                if not resumed:
                    self.bianli_pending = cast
                cast.log("unknown" if resumed else "pending", "hud_hidden", samples)
                return None
            samples.append((sp, keyboard_ultimate_ready(image, check_controls=False),
                            keyboard_ultimate_ready(image)))
        result = cast.assess(samples, time.monotonic() - cast.started)
        if result == "retry" and not resumed:
            cast.log("retry_due", "still_ready", samples)
            cast.attempt = 2
            cast.before = samples[-1][0]
        else:
            cast.log("confirmed" if result == "confirmed" else "unknown",
                     "sp_drop_and_dark" if result == "confirmed" else "no_consistent_change", samples)
        return image

    def _bianli_ultimate(self, context, key, floor, image, delay):
        cast = BianliCast(key, floor, time.monotonic(), bianli_energy(image))
        for attempt in (1, 2):
            if self._stopped(context):
                return None
            result = context.run_action(self._input_node(context, "ultimate"))
            if not self._action_sent("ultimate", result):
                cast.log("unknown", "input_failed")
                raise RuntimeError("时序之律者必杀输入失败")
            self.ultimate_at[key] = time.monotonic()
            cast.log("first" if attempt == 1 else "retry")
            label = "ultimate" if attempt == 1 else "必杀仍亮，补按一次"
            print(f"CharacterCombat: {key[1]}/{key[2]} {label}", flush=True)
            if not self._wait(context, delay):
                cast.log("unknown", "stopped")
                return None
            image = self._bianli_verify(context, cast, self._battle_frame(context))
            if image is None or cast.attempt == attempt:
                return image

    def weapon_ultimate_keyboard(self, context):
        return self._is_desktop(context) and self._weapon_ultimate_keyboard(context)

    @staticmethod
    def _weapon_ultimate_keyboard(context):
        for name, code in (("weapon", 85), ("ultimate", 73)):
            data = context.get_node_data(f"角色战斗-按键-{name}") or {}
            action = data.get("action")
            params = action.get("param", {}) if isinstance(action, dict) else data
            if params.get("key") not in (code, [code]):
                return False
        return True

    @staticmethod
    def _refresh_gate(context, image):
        gate = context.run_recognition("乐土自动-刷新门", image)
        return bool(gate and gate.hit)

    def peregrine_keyboard(self, context):
        if not self.weapon_ultimate_keyboard(context):
            return False
        for name, code in (("dodge", 75), ("branch", 74)):
            data = context.get_node_data(f"角色战斗-按键-{name}") or {}
            action = data.get("action")
            params = action.get("param", {}) if isinstance(action, dict) else data
            if params.get("key") not in (code, [code]):
                return False
        return True

    def _peregrine_observe(self, context, image=None):
        if self._stopped(context):
            return None
        if image is None:
            image = self._battle_frame(context)
        if image is None or self._stopped(context) or self._refresh_gate(context, image):
            return None
        return peregrine_hud(image)

    def _peregrine_record(self, action, reason, hud):
        if self.peregrine_trace:
            self.peregrine_trace(action, reason, hud, self.peregrine.capacity)

    def _peregrine_combo(self, context, image, profile):
        """每个动作后重读战场。短时间内没有可用技能时交还外层，检查结算与助战。"""
        hud = self._peregrine_observe(context, image)
        end = time.monotonic() + 4.
        while hud is not None and time.monotonic() < end and not self._stopped(context):
            action, reason = self.peregrine.choose(hud, time.monotonic())
            if action == "branch":
                self._peregrine_record("branch", reason, hud)
                if not self._timed_hold(context, "branch", profile, self._peregrine_hold):
                    return False
                if not self._wait(context, .20):
                    return False
                hud = self._peregrine_observe(context)
                spent = hud is not None and hud.sword_stacks is not None and hud.sword_stacks < 4
                self._peregrine_record("released", "sword_spent" if spent else "unknown", hud)
                continue
            if action == "ultimate":
                return self._peregrine_ultimate(context, hud, reason)
            if action:
                if self._stopped(context):
                    return False
                result = context.run_action(self._input_node(context, action))
                if not self._action_sent(action, result):
                    return False
                self.peregrine.sent(action, time.monotonic())
                self._peregrine_record(action, reason, hud)
            # 截图和识别也会耗时，不再叠加整段固定循环的间隔。
            if not self._wait(context, .12 if action else .075):
                return False
            hud = self._peregrine_observe(context)
        return not self._stopped(context)

    def _peregrine_hold(self, context, seconds):
        """仅在四格满时按住 J。剑势消耗、战斗界面消失或任务停止时松手。"""
        start = time.monotonic()
        self.peregrine.sent("branch", start)
        end = start + min(1.6, seconds)
        while time.monotonic() < end:
            if not self._wait(context, max(0., min(.18, end - time.monotonic()))):
                return False
            if time.monotonic() >= end:
                break
            hud = self._peregrine_observe(context)
            if hud is None:
                break
            if (time.monotonic() - start >= .40 and hud.sword_stacks is not None
                    and hud.sword_stacks < 4):
                break
        return not self._stopped(context)

    def _peregrine_ultimate(self, context, before, reason):
        # I 亮起不代表这次按键已经生效。持续亮起且能量未消耗时最多补一次。
        for attempt in range(2):
            if self._stopped(context):
                return False
            result = context.run_action(self._input_node(context, "ultimate"))
            if not self._action_sent("ultimate", result):
                return False
            cast_at = time.monotonic()
            self.peregrine.sent("ultimate", cast_at)
            self._peregrine_record("retry" if attempt else "ultimate", reason, before)
            dark = False
            for delay in (.50, .25):
                if not self._wait(context, delay):
                    return False
                after = self._peregrine_observe(context)
                if after is None:
                    self._peregrine_record("lost_hud", "stop", None)
                    return not self._stopped(context)
                if before.sp - after.sp >= .15:
                    self._peregrine_record("sp_drop", "spent", after)
                    return True
                if dark and not after.ultimate:
                    self._peregrine_record("dimmed", "cooldown", after)
                    return True
                dark = not after.ultimate
            if (after.sword_stacks == 4 or not self.peregrine.can_cast(after)
                    or time.monotonic() - cast_at > 1.65
                    or after.hp < before.hp - .05):
                break
            before = after
        self._peregrine_record("unconfirmed", "stop", after)
        return not self._stopped(context)

    def helia_keyboard(self, context):
        """白矢只在已校准的纯键盘布局使用动态连招，分支必须确实映射到 J。"""
        if not self.weapon_ultimate_keyboard(context):
            return False
        data = context.get_node_data("角色战斗-按键-branch") or {}
        action = data.get("action")
        params = action.get("param", {}) if isinstance(action, dict) else data
        return params.get("key") in (74, [74])

    def _helia_observe(self, context, image=None):
        if self._stopped(context):
            return None
        if image is None:
            image = self._battle_frame(context)
        if image is None or self._stopped(context) or self._refresh_gate(context, image):
            return None
        return helia_hud(image)

    def _helia_log(self, action, hud):
        if self.helia_trace:
            self.helia_trace(action, hud)

    @staticmethod
    def _helia_can_cast(hud):
        return hud is not None and hud.ready and hud.sp >= (.20 if hud.hp <= .60 else .85)

    def _helia_combo(self, context, profile, image, key):
        """白矢以武器起手，低血量优先续航，健康时能量接近上限才插入必杀。"""
        hud = self._helia_observe(context, image)
        for index in range(4):
            if hud is None or self._stopped(context):
                return not self._stopped(context)
            # 三次武器输入是出招前置，不能凭计数断定技能已释放。还要核对同帧能量和 I。
            if (self.helia_weapons >= 3 and self._helia_can_cast(hud)
                    and time.monotonic() - self.ultimate_at.get(key, -1000) >= 3):
                # 实测 U、I 按下间隔不足 0.6 秒时常吞首按。扣除 U 的 50ms，
                # 只补足收招时间，并用新画面核对。低血时直接抢救，不额外等待。
                if hud.hp > .60 and self.helia_weapon_at is not None:
                    remaining = self.helia_weapon_at + .55 - time.monotonic()
                    if remaining > 0:
                        if not self._wait(context, remaining):
                            return False
                        hud = self._helia_observe(context)
                        if not self._helia_can_cast(hud):
                            return not self._stopped(context)
                self.helia_weapons = 0
                return self._helia_ultimate(context, profile, hud, key)
            if index == 3:
                break
            result = context.run_action(self._input_node(context, "weapon"))
            if not self._action_sent("weapon", result):
                return False
            self.helia_weapon_at = time.monotonic()
            self.helia_weapons = min(3, self.helia_weapons + 1)
            self._helia_log("weapon", hud)
            if not self._wait(context, profile["interval_ms"] / 1000):
                return False
            hud = self._helia_observe(context)
        return not self._stopped(context)

    def _helia_after_cast(self, context):
        # 必杀演出可能暂时遮住 HUD。期间只观察，不在看不到血条时继续输入。
        end = time.monotonic() + 1.5
        while not self._stopped(context):
            current = self._helia_observe(context)
            if current is not None or time.monotonic() >= end:
                return current
            if not self._wait(context, .16):
                break
        return None

    def _helia_ultimate(self, context, profile, before, key):
        """按键回执只代表输入。复核能量消耗或连续两帧必杀变暗，才接长按。"""
        current = before
        for attempt in range(2):
            if self._stopped(context):
                return False
            # 武器命中可能在两次 I 之间回能，补按后的扣费应与补按前的读数比。
            cast_sp = current.sp
            result = context.run_action(self._input_node(context, "ultimate"))
            if not self._action_sent("ultimate", result):
                return False
            self.ultimate_at[key] = time.monotonic()
            self._helia_log("retry" if attempt else "ultimate", current)
            if not self._wait(context, .48):
                return False
            current = self._helia_after_cast(context)
            if current is None:
                self._helia_log("lost_hud", None)
                return not self._stopped(context)
            if cast_sp - current.sp >= .10:
                break
            dark = not current.ready
            # 有效补按最早在 U 松开约 1.3 秒后。健康时首按已经等过收招，
            # 两次读图之间只补足剩余时间，仍留至少 100ms 防止复用旧画面。
            delay = .22
            if (not attempt and not dark and before.hp > .60 and current.hp > .60
                    and self.helia_weapon_at is not None):
                delay = min(delay, max(.10, self.helia_weapon_at + 1.30 - time.monotonic()))
            if not self._wait(context, delay):
                return False
            current = self._helia_observe(context)
            if current is None:
                self._helia_log("lost_hud", None)
                return not self._stopped(context)
            if cast_sp - current.sp >= .10 or (dark and not current.ready):
                break
            # HUD 被演出长时间遮挡后才恢复时，不再根据上一次输入补发。
            if not self._helia_can_cast(current) or time.monotonic() - self.ultimate_at[key] > 1.5:
                self._helia_log("unconfirmed", current)
                return True
        else:
            self._helia_log("unconfirmed", current)
            return True
        self._helia_log("sp_drop" if cast_sp - current.sp >= .10 else "dimmed", current)
        if current.hp > .60 or self._stopped(context):
            return not self._stopped(context)
        self._helia_log("hold_attack", current)
        if not self._timed_hold(context, "branch", profile, self._helia_hold):
            return False
        self._helia_log("released", self._helia_observe(context))
        return not self._stopped(context)

    def _helia_hold(self, context, seconds):
        """长按期间持续复核战场。切页、阵亡或回血充分时提前抬键。"""
        end = time.monotonic() + min(seconds, 2.)
        while time.monotonic() < end:
            if not self._wait(context, min(.18, max(0., end - time.monotonic()))):
                return False
            if time.monotonic() >= end:
                break
            hud = self._helia_observe(context)
            if hud is None or hud.hp >= .85:
                break
        return not self._stopped(context)

    def _mei_combo(self, context, profile, image):
        """悬光三击后可能免耗能。四次点按给普攻留出衔接窗口，两段必杀各自复核。"""
        attacks = blades = 0
        first = True
        opening = profile["cycle"].count("attack")
        deadline = time.monotonic() + 4.5
        while image is not None and time.monotonic() < deadline and not self._stopped(context):
            if self._refresh_gate(context, image) or getattr(image, "shape", ()) != (720, 1280, 3):
                return True
            # 只在起手时用一次武器。悬光会扣血，回能期间不能反复抢按 U。
            weapon = np.count_nonzero(image[559:606, 1096:1143].min(axis=2) > 210) > 300
            attack = np.count_nonzero(image[628:675, 1179:1226].min(axis=2) > 210) > 80
            if attacks >= opening and keyboard_ultimate_ready(image):
                action = "ultimate"
                blades += 1
            elif first and weapon:
                action = "weapon"
            elif attack:
                action = "attack"
                attacks += 1
            else:
                return True
            first = False
            if self._stopped(context):
                return False
            result = context.run_action(self._input_node(context, action))
            if not self._action_sent(action, result):
                return False
            delay = profile["action_delay_ms"].get(action, profile["interval_ms"]) / 1000
            if not self._wait(context, delay):
                return False
            if blades == 2:
                return True
            image = self._battle_frame(context)
        return not self._stopped(context)

    def _dragon_observe(self, context, confirm_hold=None):
        image = self._battle_frame(context, confirm_hold)
        if image is None or self._stopped(context) or self._refresh_gate(context, image):
            return None
        return read_dragon_hud(image)

    def _dragon_burst(self, context, profile, image):
        """每个输入均使用新画面。短按后只等喷吐提示，超时交回外层复核战场。"""
        if self._refresh_gate(context, image):
            return True
        hud = read_dragon_hud(image)
        end = time.monotonic() + DRAGON_BURST_S
        waiting = False
        retry_at = None
        while time.monotonic() < end and not self._stopped(context):
            if hud is not None and hud.hold:
                if self.dragon_trace:
                    self.dragon_trace("hold_ultimate", hud)
                return self._timed_hold(context, "hold_ultimate", profile, self._dragon_hold)
            # 被其他动作打断时短按可能未生效。持续满层且必杀仍亮才允许补按一次。
            if (waiting and retry_at is not None and time.monotonic() >= retry_at
                    and hud is not None and hud.flames == 3 and hud.ultimate):
                waiting = False
            action = None
            if not waiting and hud is not None:
                if hud.flames == 3 and hud.ultimate:
                    action = "ultimate"
                elif hud.weapon:
                    action = "weapon"
            if self.dragon_trace:
                self.dragon_trace(action or ("wait_prompt" if waiting else "wait_skill"), hud)
            if action:
                if self._stopped(context):
                    return False
                result = context.run_action(self._input_node(context, action))
                if not self._action_sent(action, result):
                    return False
                if action == "ultimate":
                    waiting = True
                    retry_at = time.monotonic() + 1.3 if retry_at is None else None
                    end = time.monotonic() + DRAGON_PROMPT_WAIT_S
            delay = profile["interval_ms"] / 1000 if action == "weapon" else .08
            if not self._wait(context, delay):
                return False
            hud = self._dragon_observe(context)
            if hud is None and not waiting:
                return True
        return not self._stopped(context)

    def _dragon_hold(self, context, _seconds):
        """已按住 I 后，连续两帧有喷吐提示才能补一次通用战斗 HUD 漏检。"""
        end = time.monotonic() + DRAGON_HOLD_LIMIT_S
        misses = 0
        recovered = False

        def confirm_hold(image):
            nonlocal recovered
            if recovered or misses or ("key", 73) not in self.pending_up or self._stopped(context):
                return False
            recovered = read_dragon_hud(image).hold
            return recovered

        while time.monotonic() < end:
            if not self._wait(context, min(.09, max(0, end - time.monotonic()))):
                return False
            hud = self._dragon_observe(context, confirm_hold)
            if self.dragon_trace:
                self.dragon_trace("holding", hud)
            if hud is None:
                break
            misses = 0 if hud.hold else misses + 1
            if misses >= 2:
                break
        return not self._stopped(context)

    def _input_node(self, context, action):
        """返回该动作要执行的节点名：桌面端用键码节点，缺失时回退触摸点击。"""
        cached = self.input_nodes.get(action)
        if cached:
            return cached
        candidate = f"角色战斗-按键-{action}"
        try:
            name = candidate if context.get_node_data(candidate) else TOUCH_NODE
        except Exception:
            name = TOUCH_NODE
        self.input_nodes[action] = name
        return name

    def _press_attack(self, context, key):
        """TouchDown/Up 共用独立触点，KeyUp 复用本轮按下的键码。"""
        node = "按下攻击_action"
        data = context.get_node_data(node) or {}
        action = data.get("action")
        action_type = action.get("type") if isinstance(action, dict) else action
        if action_type == "KeyDown":
            params = action.get("param", {}) if isinstance(action, dict) else data
            self.hold_params = {"key": params["key"]}
            override = None
        else:
            self.hold_params = {"contact": HOLD_CONTACT}
            override = {node: {"action": {"param": self.hold_params}}}
        if self._stopped(context):
            return False
        # 即使按下时异常也补一次松开，避免设备已收到输入而回执丢失。
        self.hold_key = key
        result = context.run_action(node, pipeline_override=override)
        self.hold_at = time.monotonic()
        return self._action_sent("hold_attack", result)

    def _move_short(self, context, key, profile):
        """相对当前视角短走；不代表已锁定敌人。"""
        controller = context.tasker.controller
        vectors = profile.get("movement_vectors") or ((0, -62), (38, -50), (-38, -50), (0, -62))
        index = self.movement_index.get(key, 0)
        dx, dy = vectors[index % len(vectors)]
        self.movement_index[key] = index + 1
        if MoveInput.walk(context, dx, float(profile.get("movement_hold_ms", 260)) / 1000.0, dy, stop_event=self.stop_event):
            return True                                     # 桌面端没有摇杆，改用 WASD
        held = DesktopInput.hold(context)  # 桌面端要先按住 Alt 才能拖视角，安卓端恒为 False
        try:
            if not controller.post_touch_down(153, 571).wait().succeeded:
                return False
            if not controller.post_touch_move(153 + int(dx), 571 + int(dy)).wait().succeeded:
                controller.post_touch_up().wait()
                return False
            done = self._wait(context, float(profile.get("movement_hold_ms", 260)) / 1000.0)
            return controller.post_touch_up().wait().succeeded and done
        except Exception as exc:
            print(f"CharacterCombat movement stopped: {type(exc).__name__}: {exc}", flush=True)
            try:
                controller.post_touch_up().wait()
            except Exception:
                pass
            return False
        finally:
            DesktopInput.release(context, held)

    def _release_timed(self, context):
        """无论任务是否已停止，都用原控制器松开已尝试按下的键或触点。"""
        for kind, code in reversed(self.pending_up.copy()):
            try:
                controller = context.tasker.controller
                up = controller.post_key_up if kind == "key" else controller.post_touch_up
                if up(code).wait().succeeded:
                    self.pending_up.remove((kind, code))
            except Exception as exc:
                print(f"CharacterCombat: 松开 {kind} {code} 失败 {exc}", flush=True)
        return not self.pending_up

    def _timed_hold(self, context, action, profile, watch=None):
        """分开按下与松开，避免阻塞式 LongPressKey 在停止后仍继续长按。"""
        button, field, default_ms = TIMED_HOLDS[action]
        node = self._input_node(context, "branch" if action == "branch" else button)
        controller = context.tasker.controller
        if self._stopped(context):
            return False
        try:
            if node == TOUCH_NODE:
                x, y = MUMU_TOUCH_ACTIONS[button]
                self.pending_up.append(("touch", 0))
                if not controller.post_touch_down(x, y).wait().succeeded:
                    return False
            else:
                data = context.get_node_data(node)
                spec = data["action"]
                params = spec["param"] if isinstance(spec, dict) else data
                default_ms = params.get("duration", default_ms)
                keys = params["key"]
                if isinstance(keys, int):
                    keys = [keys]
                if not keys:
                    return False
                for code in keys:
                    if self._stopped(context):
                        return False
                    # 按下前登记，防止已下发却没收到成功回执时漏松。
                    self.pending_up.append(("key", code))
                    if not controller.post_key_down(code).wait().succeeded:
                        return False
            # 按下已成功，即使战斗结束导致提前松开，也只记录这一次长按。
            self.recent_actions.append(action)
            done = (watch or self._wait)(context, float(profile.get(field, default_ms)) / 1000.0)
        finally:
            released = self._release_timed(context)
        return done and released
